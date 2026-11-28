from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import config, http
from .admin import router as admin_router
from .api import error_body
from .api import router as api_router
from .providers import gemini_web_auth
from .state import AppState


class BodyLimit:
    """Chặn body quá lớn: từ chối sớm theo Content-Length, và đếm byte khi client gửi chunked."""

    def __init__(self, app: ASGIApp, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.max_bytes <= 0:
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = 0
        if declared > self.max_bytes:
            await self._reject(scope, send)
            return
        seen = 0

        async def limited_receive():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body") or b"")
                if seen > self.max_bytes:
                    raise HTTPException(413, f"Body vượt quá {self.max_bytes / (1024 * 1024):g} MB")
            return message

        await self.app(scope, limited_receive, send)

    async def _reject(self, scope: Scope, send: Send) -> None:
        fmt = "anthropic" if scope["path"].endswith("/messages") else "chat"
        body = error_body(fmt, 413, f"Body vượt quá {self.max_bytes / (1024 * 1024):g} MB")
        await JSONResponse(body, status_code=413)(scope, _drain, send)


async def _drain():
    return {"type": "http.request", "body": b"", "more_body": False}


def create_app(state: AppState | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        import asyncio

        app.state.loop = asyncio.get_running_loop()
        app.state.app.usage.start()
        app.state.app.keepalive.start()
        yield
        await app.state.app.keepalive.stop()
        await app.state.app.usage.stop()
        await http.close()
        await gemini_web_auth.close()

    app = FastAPI(title="UniRouter", version=config.VERSION, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.app = state or AppState()

    def fmt_of(request: Request) -> str:
        return "anthropic" if request.url.path.endswith("/messages") else "chat"

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith("/admin"):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
        return JSONResponse(error_body(fmt_of(request), exc.status_code, str(exc.detail)), status_code=exc.status_code,
                            headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        return JSONResponse(error_body(fmt_of(request), 400, str(exc.errors())[:500]), status_code=400)

    @app.get("/")
    async def root():
        return RedirectResponse("/admin")

    db_check = {"at": 0.0, "error": None}

    @app.get("/health")
    @app.get("/healthz")
    async def health():
        """Cho UptimeRobot / health check của Render. Kiểm tra CSDL tối đa mỗi phút một lần (Postgres ở xa)."""
        import asyncio
        import time

        st = app.state.app
        if time.monotonic() - db_check["at"] > 60:
            db_check["at"] = time.monotonic()
            try:
                await asyncio.to_thread(st.store.ping)
                db_check["error"] = None
            except Exception as e:  # noqa: BLE001
                db_check["error"] = f"{type(e).__name__}: {e}"[:200]
        body = {"ok": db_check["error"] is None, "version": config.VERSION, "storage": st.store.kind,
                "providers": sum(1 for p in st.store.providers.values()
                                 if p["enabled"] and st.store.provider_connections(p["id"]))}
        if db_check["error"]:
            body["error"] = "Không truy cập được cơ sở dữ liệu: " + db_check["error"]
            return JSONResponse(body, status_code=503)
        return body

    app.include_router(api_router)
    app.include_router(admin_router)
    app.add_middleware(BodyLimit, max_bytes=int(config.MAX_BODY_MB * 1024 * 1024))
    return app
