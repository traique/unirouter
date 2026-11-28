import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="unirouter-test-")
os.environ.update({"DATA_DIR": TMP, "MASTER_API_KEY": "master-test", "ADMIN_PASSWORD": "pw", "ADMIN_USERNAME": "admin",
                   "SECRET_KEY": "test-secret", "COOKIE_SECURE": "false"})
for _k in ("RENDER", "RENDER_EXTERNAL_URL", "PUBLIC_URL", "DATABASE_URL"):
    os.environ.pop(_k, None)
# Đặt TEST_DATABASE_URL (vd postgresql://postgres:pw@127.0.0.1:5432/unirouter_test) để chạy CẢ bộ test trên Postgres.
# Mỗi lần chạy dùng một schema riêng và xóa schema đó khi xong.
TEST_PG = os.environ.get("TEST_DATABASE_URL", "").strip()
PG_SCHEMA = f"unirouter_test_{os.getpid()}"
if TEST_PG:
    os.environ["DATABASE_URL"] = TEST_PG
    os.environ["DATABASE_SCHEMA"] = PG_SCHEMA


def drop_pg_schema(url: str, schema: str) -> None:
    import psycopg

    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def pytest_sessionfinish(session, exitstatus):
    if TEST_PG:
        try:
            drop_pg_schema(TEST_PG, PG_SCHEMA)
        except Exception as e:  # noqa: BLE001
            print(f"không xóa được schema test {PG_SCHEMA}: {e}")

import uvicorn  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def serve(app, port: int) -> uvicorn.Server:
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            return server
        time.sleep(0.05)
    raise RuntimeError("server không khởi động")


@pytest.fixture(scope="session")
def env():
    from tests import mock_upstream
    from unirouter.app import create_app
    from unirouter.providers import codex_auth, gemini_web
    from unirouter.providers import copilot_protocol as cp
    from unirouter.providers import gemini_web_auth as gwa

    up_port = free_port()
    serve(mock_upstream.app, up_port)
    up = f"http://127.0.0.1:{up_port}"
    codex_auth.AUTH_BASE = up + "/auth"
    codex_auth.AUTHORIZE_URL = up + "/auth/authorize"
    # Trỏ Gemini Web vào mock
    gwa.APP_URL = up + "/gw/app"
    gwa.ROTATE_URL = up + "/gw/RotateCookies"
    gemini_web.BASE = up
    gemini_web.STREAM_PATH = "/gw/stream"
    gemini_web.UPLOAD_URL = up + "/gw/upload"
    # Trỏ Copilot vào mock (hub WebSocket + token + upload)
    cp.CHATHUB_URL = f"ws://127.0.0.1:{up_port}/cp/hub/{{oid}}@{{tenant}}"
    cp.TOKEN_URL = up + "/cp/token"
    cp.UPLOAD_URL = up + "/cp/upload"

    app = create_app()
    st = app.state.app
    st.store.upsert_provider({"id": "mock", "alias": "mk", "name": "Mock", "type": "openai", "base_url": up + "/oai/v1",
                              "models": ["ok", "tool", "fail500", "rate429", "badreq", "nomodel", "slow", "midfail",
                                         "streamerr", "nostream", "nostreamopt"]})
    st.store.upsert_provider({"id": "mock2", "alias": "mk2", "name": "Mock 2", "type": "openai",
                              "base_url": up + "/oai/v1", "models": ["ok"]})
    st.store.add_connection("mock", "good", {"api_key": "good"})
    st.store.add_connection("mock2", "good2", {"api_key": "good"})
    st.store.upsert_provider({"id": "codex", "base_url": up + "/codex/responses",
                              "models": ["gpt-ok", "gpt-tool", "gpt-overload", "gpt-limit", "gpt-slow"]})
    # access token sắp hết hạn -> buộc refresh qua mock /auth/oauth/token
    st.store.add_connection("codex", "chatgpt-1", {"access_token": mock_upstream.access_token(60), "refresh_token": "rt-1",
                                                   "expires_at": int(time.time() * 1000) + 60_000},
                            {"account_id": "acc-123"})
    st.store.upsert_provider({"id": "gemini-web", "alias": "gmw", "name": "Gemini Web", "type": "gemini_web",
                              "base_url": up + "/gw", "models": ["gemini-web"], "options": {"temporary_chats": True}})
    st.store.add_connection("gemini-web", "gw-1", {"cookies": {"__Secure-1PSID": "GOODPSID", "SID": "x"}, "rotated_at": 0},
                            {"cookie_fp": "GOODPS…"})
    # access token "cp-old" không phải JWT -> hub từ chối 403 -> provider phải tự làm mới bằng refresh token
    st.store.add_connection("ms-copilot", "cp-1", {"access_token": "cp-old", "refresh_token": "cp-rt-0",
                                                "oid": mock_upstream.CP_OID, "anchor": f"Oid:{mock_upstream.CP_OID}@t",
                                                "expires_at": int(time.time() * 1000) + 8 * 3600_000,
                                                "refreshed_at": int(time.time() * 1000)},
                            {"account_id": mock_upstream.CP_OID})
    port = free_port()
    serve(app, port)
    return {"base": f"http://127.0.0.1:{port}", "app": app, "st": st, "mock": mock_upstream, "up": up}


def run_in_app(env, coro, timeout: float = 30):
    """Chạy một coroutine trên event loop của app đang phục vụ (session curl_cffi/httpx gắn với loop đó)."""
    import asyncio

    return asyncio.run_coroutine_threadsafe(coro, env["app"].state.loop).result(timeout)


@pytest.fixture()
def admin(env):
    """Client đã đăng nhập admin (có cookie phiên + header CSRF) cho các test gọi /admin/api."""
    import httpx

    c = httpx.Client(base_url=env["base"], headers={"X-Requested-With": "unirouter"})
    r = c.post("/admin/api/login", json={"username": "admin", "password": "pw"})
    assert r.status_code == 200
    yield c
    c.close()
