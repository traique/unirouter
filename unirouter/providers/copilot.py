"""Provider Microsoft Copilot: chat qua copilot.com bằng tài khoản Microsoft (token dán từ trình duyệt).

Mỗi request:
  1. ensure_access_token() -> access token còn hạn (tự làm mới bằng refresh token),
  2. upload ảnh đầu vào (nếu có) lên UploadFile, nhận docId,
  3. mở WebSocket SignalR tới chat hub, gửi handshake + ping + frame chat, đọc record tới khi xong.

Giới hạn có chủ đích:
  - KHÔNG hỗ trợ tool/function calling: request có tools báo scope "target" để router thử nguồn khác.
  - Mỗi tài khoản chỉ chạy một lượt một lúc (socket của Copilot không chịu được hội thoại song song):
    request đến sau xếp hàng chờ (asyncio.Semaphore theo connection), không lỗi.
  - Ba "model" chỉ là chế độ trả lời (quick / auto / deep), không phải model thật. Deep có stream
    tóm tắt suy nghĩ -> sự kiện "reasoning".
  - Mỗi request là một hội thoại mới (gửi cả lịch sử trong prompt), không dùng conversation_id của Copilot.
  - Tạo ảnh: hỏi Copilot vẽ rồi tải ảnh https về trả dạng b64_json (api.finish_images thêm url).
  - Không embeddings.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote, urlencode

from .. import config, http, media
from ..formats.common import message_images, messages_text
from . import copilot_auth as ca
from . import copilot_protocol as cp
from .base import CallContext, Event, Provider, ProviderError, Target

MAX_IMAGES = 4
MAX_IMAGE_BYTES = 20 * 1024 * 1024
IMAGE_ONLY_PROMPT = "Describe the uploaded image(s)."
IDLE_TIMEOUT = 90  # giây không có frame nào -> coi như socket treo
IMAGE_PROMPT = "Generate an image: {prompt}"

# Tên model -> tone. Tên ổn định, không gắn model thật vì Microsoft đổi model phía sau liên tục.
MODELS: dict[str, str] = {
    "copilot-auto": cp.TONE_AUTO,
    "copilot-quick": cp.TONE_QUICK,
    "copilot-deep": cp.TONE_DEEP,
}
ALIASES = {"copilot": "copilot-auto", "copilot-fast": "copilot-quick", "copilot-think": "copilot-deep",
           "copilot-reasoning": "copilot-deep"}
DEFAULT_MODELS = list(MODELS)
# reasoning_effort kiểu OpenAI -> tone (Copilot chỉ có 3 mức, không có budget token).
EFFORT_TONES = {"none": cp.TONE_QUICK, "minimal": cp.TONE_QUICK, "low": cp.TONE_AUTO, "medium": cp.TONE_AUTO,
                "high": cp.TONE_DEEP, "xhigh": cp.TONE_DEEP, "max": cp.TONE_DEEP}


def resolve_tone(model: str, body: dict[str, Any] | None = None) -> str:
    """Tên model (kể cả hậu tố -low/-high như ChatGPT) thắng; model chung "copilot-auto"/"copilot" mới xét
    reasoning_effort trong body."""
    name = model
    suffix = None
    for level in EFFORT_TONES:
        if name.endswith(f"-{level}"):
            name, suffix = name[: -len(level) - 1], level
            break
    name = ALIASES.get(name, name)
    if name not in MODELS:
        raise ProviderError(400, f"Copilot không có model '{model}'. Dùng: {', '.join(MODELS)}", "request")
    if suffix:
        return EFFORT_TONES[suffix]
    if name == "copilot-auto" and body:
        effort = body.get("reasoning_effort")
        if effort is None and isinstance(body.get("reasoning"), dict):
            effort = body["reasoning"].get("effort")
        if isinstance(effort, str) and effort.lower() in EFFORT_TONES:
            return EFFORT_TONES[effort.lower()]
    return MODELS[name]


def hub_url(secret: dict[str, Any], license_type: str, request_id: str, session_id: str, conversation_id: str) -> str:
    query = {
        "chatsessionid": request_id,
        "XRoutingParameterSessionKey": secret["oid"],
        "clientrequestid": request_id,
        "X-SessionId": session_id,
        "ConversationId": conversation_id,
        "access_token": secret["access_token"],
        "variants": cp.VARIANTS,
        **cp.hub_params(license_type),
    }
    return cp.CHATHUB_URL.format(oid=secret["oid"], tenant=cp.MSA_TENANT) + "?" + urlencode(query, quote_via=quote, safe=",")


def _auth_error(exc: BaseException) -> bool:
    s = str(exc)
    return "401" in s or "403" in s


_CAPTCHA = ("challenge", "captcha", "turnstile")
_THROTTLE = ("throttl", "rate limit", "ratelimit", "rate_limit", "too many requests", "quota", "usage limit")
_TOO_LONG = ("token limit", "too many tokens", "too long", "maximum length", "context length", "exceeds the limit",
             "message is too large")
_AUTH = ("unauthorized", "authentication", "autherror", "invalid token", "invalid_token", "token expired",
         "expired token", "token is expired", "token is invalid", "forbidden")


def classify_turn_error(message: str) -> ProviderError:
    """Lỗi trong kết quả lượt chat -> phạm vi xử lý. Thứ tự quan trọng: "token limit" là prompt quá dài, không phải
    lỗi đăng nhập; chỉ cụm từ rõ nghĩa mới được coi là lỗi xác thực hay giới hạn tài khoản."""
    low = message.lower()
    if any(w in low for w in _CAPTCHA):
        return ProviderError(503, "Copilot yêu cầu xác minh người (captcha). Mở copilot.com trong trình duyệt đã đăng "
                                  "nhập, vượt kiểm tra rồi thử lại.", "account", 3600)
    if any(w in low for w in _TOO_LONG):
        return ProviderError(413, f"Copilot từ chối vì nội dung quá dài: {message}", "target")
    if any(w in low for w in _THROTTLE):
        return ProviderError(429, f"Copilot giới hạn tài khoản: {message}", "account", 600)
    if any(w in low for w in _AUTH):
        return ProviderError(401, f"Copilot từ chối token: {message}", "account", 300)
    return ProviderError(502, f"Copilot trả về lỗi: {message}", "target")


class CopilotProvider(Provider):
    type = "copilot"

    def __init__(self, store: Any):
        self.store = store
        self._sems: dict[str, asyncio.Semaphore] = {}

    def forget(self, cid: str) -> None:
        self._sems.pop(cid, None)

    def _sem(self, provider: dict[str, Any], cid: str) -> asyncio.Semaphore:
        n = 1
        try:
            n = max(1, int((provider.get("options") or {}).get("max_concurrency") or 1))
        except (TypeError, ValueError):
            pass
        sem = self._sems.get(cid)
        if sem is None or getattr(sem, "_uni_n", 1) != n:
            sem = asyncio.Semaphore(n)
            sem._uni_n = n  # type: ignore[attr-defined]
            self._sems[cid] = sem
        return sem

    @staticmethod
    def _tools_requested(ctx: CallContext) -> bool:
        for body in (ctx.body, ctx.responses_body):
            if body and body.get("tools") and body.get("tool_choice") != "none":
                return True
        return False

    async def open(self, target: Target, connection: dict[str, Any], ctx: CallContext) -> AsyncIterator[Event]:
        if self._tools_requested(ctx):
            raise ProviderError(400, "Copilot không hỗ trợ tool calling", "target")
        tone = resolve_tone(target.model, ctx.body)
        messages = ctx.body.get("messages") or []
        prompt = messages_text(messages)
        images = message_images(messages)
        if not prompt.strip():
            if not images:
                raise ProviderError(400, "Prompt rỗng", "request")
            prompt = IMAGE_ONLY_PROMPT
        if len(images) > MAX_IMAGES:
            raise ProviderError(400, f"Copilot nhận tối đa {MAX_IMAGES} ảnh mỗi request", "target")
        loaded = await self._load_images(images)
        opts = target.provider.get("options") or {}
        return self._run(target.provider, connection, prompt, tone, loaded,
                         include_reasoning=opts.get("include_reasoning", True) is not False)

    async def _load_images(self, urls: list[str]) -> list[tuple[str, bytes]]:
        loaded = await asyncio.gather(*(media.load_image(u, MAX_IMAGE_BYTES) for u in urls))
        out = []
        for i, got in enumerate(loaded):
            if not got:
                raise ProviderError(400, f"Copilot không đọc được ảnh #{i + 1} (cần data: base64 hoặc URL công khai, "
                                         f"tối đa {MAX_IMAGE_BYTES // (1024 * 1024)}MB)", "target")
            ctype, data = got
            if ctype not in cp.UPLOAD_MIME_EXT:
                ctype = media.sniff_mime(data)
            out.append((ctype, data))
        return out

    # ------------------------------------------------------------------ upload
    async def _upload(self, secret: dict[str, Any], ctype: str, data: bytes, conversation_id: str,
                      name: str) -> dict[str, Any]:
        ext = cp.UPLOAD_MIME_EXT.get(ctype, "png")
        data_url = f"data:{ctype};base64," + base64.b64encode(data).decode()
        body, content_type = cp.upload_form(data_url, conversation_id)
        headers = {
            "Authorization": f"Bearer {secret['access_token']}",
            "Content-Type": content_type,
            "Origin": cp.ORIGIN,
            "Referer": cp.ORIGIN + "/",
            "X-AnchorMailbox": secret.get("anchor") or f"Oid:{secret['oid']}@{cp.MSA_TENANT}",
            "X-Scenario": cp.hub_params()["scenario"],
            "X-Variants": cp.UPLOAD_VARIANTS,
        }
        url = cp.UPLOAD_URL
        try:
            resp = await http.curl_session(stateless=True).post(url, data=body, headers=headers, timeout=120,
                                                                **self._kw(**http.hv(url)))
        except Exception as e:  # noqa: BLE001
            raise ProviderError(502, f"Lỗi mạng khi upload ảnh lên Copilot: {e}", "target") from e
        if resp.status_code in (401, 403):
            raise ProviderError(resp.status_code, f"Copilot từ chối token khi upload ảnh (HTTP {resp.status_code})",
                                "account", 300)
        try:
            js = resp.json()
        except Exception:  # noqa: BLE001
            js = {}
        doc_id = js.get("docId") if isinstance(js, dict) else None
        if resp.status_code != 200 or not doc_id or (js.get("result") or {}).get("value") not in (None, "Success"):
            msg = (js.get("result") or {}).get("message") if isinstance(js, dict) else None
            raise ProviderError(502, f"Copilot không nhận ảnh (HTTP {resp.status_code}): {msg or resp.text[:200]}", "target")
        return cp.image_annotation(doc_id, f"{name}.{ext}", ext)

    @staticmethod
    def _kw(**extra: Any) -> dict[str, Any]:
        kw: dict[str, Any] = {**extra}
        if ca.proxy():
            kw["proxy"] = ca.proxy()
        return kw

    # ------------------------------------------------------------------ chat
    async def _run(self, provider: dict[str, Any], connection: dict[str, Any], prompt: str, tone: str,
                   images: list[tuple[str, bytes]], include_reasoning: bool = True,
                   collect_images: list[dict[str, Any]] | None = None) -> AsyncIterator[Event]:
        from curl_cffi.requests import CurlWsFlag
        from curl_cffi.requests.websockets import WebSocketClosed, WebSocketTimeout

        opts = provider.get("options") or {}
        license_type = str(opts.get("license") or "Premium")
        cid = connection["id"]
        async with self._sem(provider, cid):
            secret = await ca.ensure_access_token(self.store, connection)
            conversation_id = str(uuid.uuid4())
            annotations: list[dict[str, Any]] = []
            seen: dict[str, dict[str, Any]] = {}
            for ctype, data in images:
                key = hashlib.sha256(data).hexdigest()
                if key not in seen:
                    seen[key] = await self._upload(secret, ctype, data, conversation_id, f"image{len(seen) + 1}")
                annotations.append(seen[key])

            parser = cp.TurnParser()
            text_out = ""
            produced = False
            deadline = time.monotonic() + config.REQUEST_TIMEOUT
            for attempt in range(2):
                request_id = str(uuid.uuid4())
                session_id = str(uuid.uuid4())
                url = hub_url(secret, license_type, request_id, session_id, conversation_id)
                try:
                    ws = await http.curl_session(stateless=True).ws_connect(url, headers={"Origin": cp.ORIGIN}, timeout=30,
                                                                            **self._kw(**http.hv(url)))
                except Exception as e:  # noqa: BLE001 - CurlError
                    if _auth_error(e):
                        if attempt == 0:
                            secret = await ca.ensure_access_token(self.store, connection, force=True)
                            continue
                        raise ProviderError(401, f"Copilot từ chối token: {e}", "account", 300) from e
                    raise ProviderError(502, f"Không kết nối được chat hub của Copilot: {e}", "target") from e
                retry = False  # hub báo token bị từ chối trước khi có chữ nào: làm mới token, mở socket mới
                try:
                    await ws.send(cp.HANDSHAKE, CurlWsFlag.TEXT)
                    await ws.send(cp.PING, CurlWsFlag.TEXT)
                    frame = cp.chat_frame(prompt, request_id, session_id, True, annotations or None, tone=tone)
                    await ws.send(cp.encode(frame), CurlWsFlag.TEXT)
                    buffer = b""
                    while not parser.done:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise ProviderError(504, f"Copilot quá {int(config.REQUEST_TIMEOUT)}s chưa trả lời xong", "target")
                        try:
                            chunk, flags = await ws.recv(timeout=min(IDLE_TIMEOUT, remaining))
                        except WebSocketTimeout:
                            raise ProviderError(504, f"Copilot im lặng quá {IDLE_TIMEOUT}s", "target") from None
                        except WebSocketClosed:
                            break
                        if flags & CurlWsFlag.CLOSE:
                            break
                        buffer += chunk
                        *complete, buffer = buffer.split(b"\x1e")
                        for record in cp.split_records(b"\x1e".join(complete)):
                            for ev in parser.feed(record):
                                if ev["type"] == "text":
                                    produced = True
                                    text_out += ev["text"]
                                    yield ev
                                elif ev["type"] == "reasoning":
                                    produced = True
                                    if include_reasoning:
                                        yield ev
                                elif ev["type"] == "image":
                                    if collect_images is not None:
                                        collect_images.append(ev)
                                    else:
                                        md = f"\n\n![image]({ev['url']})\n" if not ev["url"].startswith("data:") else ""
                                        if md:
                                            produced = True
                                            text_out += md
                                            yield {"type": "text", "text": md}
                            if parser.error:
                                err = classify_turn_error(str(parser.error))
                                if err.status == 401 and not produced and attempt == 0:
                                    retry = True
                                    break
                                raise err
                            if parser.done:
                                break
                        if retry:
                            break
                finally:
                    try:
                        await ws.close()
                    except Exception:  # noqa: BLE001
                        pass
                if retry:
                    secret = await ca.ensure_access_token(self.store, connection, force=True)
                    parser = cp.TurnParser()
                    continue
                if not parser.done:
                    raise ProviderError(502, "Copilot đóng kết nối trước khi trả lời xong" if not produced
                                        else "Copilot ngắt giữa chừng", "target")
                break
            if not text_out and not parser.images and collect_images is None:
                raise ProviderError(502, "Copilot trả về rỗng (giao thức có thể đã đổi)", "target")
            self.store.set_connection_error(cid, None)
            yield {"type": "usage", "input": len(prompt) // 4, "output": max(1, len(text_out) // 4), "cached": 0}
            yield {"type": "finish", "reason": "stop"}

    # ------------------------------------------------------------------ images
    async def images(self, target: Target, connection: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            raise ProviderError(400, "Thiếu prompt", "request")
        try:
            n = max(1, min(int(body.get("n") or 1), 4))
        except (TypeError, ValueError):
            raise ProviderError(400, "n phải là số nguyên", "request") from None
        found: list[dict[str, Any]] = []
        text = ""
        async for ev in self._run(target.provider, connection, IMAGE_PROMPT.format(prompt=prompt), cp.TONE_AUTO, [],
                                  include_reasoning=False, collect_images=found):
            if ev["type"] == "text":
                text += ev["text"]
        if not found:
            raise ProviderError(502, f"Copilot không trả về ảnh: {text[:200]}", "target")
        data: list[dict[str, Any]] = []
        for img in found[:n]:
            url = img["url"]
            if url.startswith("data:"):
                b64 = url.split(",", 1)[1] if "," in url else ""
            else:
                got = await media.download_image(url, MAX_IMAGE_BYTES)
                if not got:
                    continue
                b64 = base64.b64encode(got[1]).decode()
            if b64:
                data.append({"b64_json": b64, "revised_prompt": img.get("caption") or prompt})
        if not data:
            raise ProviderError(502, "Không tải được ảnh Copilot đã tạo", "target")
        return {"created": int(time.time()), "data": data}

    async def list_models_detailed(self, provider: dict[str, Any], connection: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"id": m, "free": True} for m in (provider.get("models") or DEFAULT_MODELS)]
