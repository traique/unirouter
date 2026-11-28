"""Phiên đăng nhập Microsoft Copilot (copilot.com): nhập token, làm mới token.

Giống ChatGPT (Codex): access token sống ~8 giờ, có refresh token; làm mới bằng một POST thuần HTTP tới
login.microsoftonline.com (bắt chước request mà MSAL broker của copilot.com gửi). Refresh token cũng
xoay nên mọi lần refresh đi qua khóa theo connection và lưu ngay vào DB.

Đăng nhập lần đầu bắt buộc qua trình duyệt (copilot.com chỉ cấp token chat cho phiên đã đăng nhập).
UniRouter không mở trình duyệt trên máy chủ: người dùng chạy `tools/copilot_login.py` trên máy mình
(hoặc `python -m copilot login` của repo copilot-server) rồi dán token.json vào trang quản trị.

Secret của connection: {access_token, refresh_token, oid, anchor, expires_at (ms), refreshed_at (ms)}.
"""
from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from typing import Any

from .. import http
from . import copilot_protocol as cp
from .base import ProviderError

# Access token sống ~8 giờ; làm mới khi còn dưới 30 phút.
REFRESH_LEAD_MS = 30 * 60 * 1000
FATAL_COOLDOWN = 10 ** 7  # refresh token bị từ chối hẳn: không thử lại mỗi 10 phút
_UUID = re.compile(r"^[0-9a-fA-F-]{32,36}$")
_locks: dict[str, asyncio.Lock] = {}
_proxy: str | None = None


def configure(proxy: str | None) -> None:
    global _proxy
    _proxy = proxy or None


def proxy() -> str | None:
    return _proxy


def forget(cid: str) -> None:
    _locks.pop(cid, None)


def _kw(**extra: Any) -> dict[str, Any]:
    kw: dict[str, Any] = {**extra}
    if _proxy:
        kw["proxy"] = _proxy
    return kw


def decode_jwt(token: str) -> dict[str, Any]:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, AttributeError):
        return {}


def _client_info_oid(body: dict[str, Any]) -> str | None:
    """MSAL trả `client_info` (base64 JSON {uid, utid}) khi gửi client_info=1; uid là object id tài khoản."""
    raw = body.get("client_info")
    if not isinstance(raw, str):
        return None
    try:
        info = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except (ValueError, TypeError):
        return None
    uid = info.get("uid") if isinstance(info, dict) else None
    return uid if isinstance(uid, str) and _UUID.match(uid) else None


def account_info(secret: dict[str, Any]) -> dict[str, Any]:
    """Nhãn không nhạy cảm để hiển thị trong trang quản trị."""
    claims = decode_jwt(secret.get("access_token") or "")
    info: dict[str, Any] = {}
    oid = secret.get("oid") or claims.get("oid")
    if oid:
        info["account_id"] = oid
    email = claims.get("preferred_username") or claims.get("email") or claims.get("upn")
    if email:
        info["email"] = email
    return info


def tokens_from_response(body: dict[str, Any], oid: str | None, anchor: str | None) -> dict[str, Any]:
    """Dựng secret từ phản hồi của token endpoint."""
    access = body.get("access_token")
    if not access:
        raise ProviderError(502, "Phản hồi token không có access_token", "request")
    claims = decode_jwt(access)
    oid = oid or claims.get("oid") or _client_info_oid(body)
    if not oid:
        raise ProviderError(400, "Không xác định được account id (oid) của tài khoản Microsoft", "request")
    now = int(time.time() * 1000)
    try:
        expires_in = int(body.get("expires_in") or 3600)
    except (TypeError, ValueError):
        expires_in = 3600
    exp = int(claims["exp"]) * 1000 if isinstance(claims.get("exp"), (int, float)) else now + expires_in * 1000
    return {
        "access_token": access,
        "refresh_token": body.get("refresh_token"),
        "oid": oid,
        "anchor": anchor or f"Oid:{oid}@{cp.MSA_TENANT}",
        "expires_at": exp,
        "refreshed_at": now,
    }


def parse_import(text: str) -> dict[str, Any]:
    """Nhận token.json của copilot-server / tools/copilot_login.py, hoặc chỉ refresh token (+ oid tùy chọn).

    Trả về secret (có thể thiếu access_token: khi đó caller phải refresh ngay).
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("Nội dung trống")
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ValueError(f"JSON không hợp lệ: {e}") from e
        if not isinstance(data, dict):
            raise ValueError("JSON phải là một object")
        tok = data.get("auth") if isinstance(data.get("auth"), dict) else data
        access = tok.get("access_token") or tok.get("accessToken")
        refresh = tok.get("refresh_token") or tok.get("refreshToken")
        if not access and not refresh:
            raise ValueError("Không tìm thấy access_token/refresh_token trong JSON")
        claims = decode_jwt(access or "")
        oid = tok.get("oid") or claims.get("oid")
        anchor = tok.get("anchor")
        if not oid and isinstance(anchor, str) and anchor.startswith("Oid:"):
            oid = anchor[4:].split("@", 1)[0]
        out: dict[str, Any] = {"access_token": access, "refresh_token": refresh, "oid": oid,
                               "anchor": anchor or (f"Oid:{oid}@{cp.MSA_TENANT}" if oid else None)}
        exp = tok.get("expires_at")
        if isinstance(exp, (int, float)):
            out["expires_at"] = int(exp * 1000) if exp < 10 ** 11 else int(exp)  # giây (token.json) hay ms
        elif isinstance(claims.get("exp"), (int, float)):
            out["expires_at"] = int(claims["exp"]) * 1000
        else:
            out["expires_at"] = 0 if not access else int(time.time() * 1000) + 3600_000
        out["refreshed_at"] = int(time.time() * 1000)
        return out
    # Dạng thô: "refresh_token" hoặc "refresh_token oid"
    parts = text.split()
    if len(parts) > 2:
        raise ValueError("Dán token.json, hoặc refresh token (kèm oid cách nhau bằng khoảng trắng)")
    refresh = parts[0]
    oid = parts[1] if len(parts) == 2 else None
    if oid and not _UUID.match(oid):
        raise ValueError("oid phải là UUID của tài khoản Microsoft")
    return {"access_token": None, "refresh_token": refresh, "oid": oid,
            "anchor": f"Oid:{oid}@{cp.MSA_TENANT}" if oid else None, "expires_at": 0,
            "refreshed_at": int(time.time() * 1000)}


async def refresh_tokens(secret: dict[str, Any]) -> dict[str, Any]:
    """Làm mới access token bằng refresh token. Lỗi -> ProviderError scope account (fatal nếu bị thu hồi)."""
    refresh = secret.get("refresh_token")
    if not refresh:
        raise ProviderError(401, "Token Copilot đã hết hạn và không có refresh token. Dán token mới.", "account",
                            FATAL_COOLDOWN)
    data = {
        "client_id": cp.CHAT_CLIENT_ID,
        "redirect_uri": cp.CHAT_REDIRECT_URI,
        "scope": cp.CHAT_SCOPE,
        "grant_type": "refresh_token",
        "refresh_token": refresh,
        "client_info": "1",
        "brk_client_id": cp.BROKER_CLIENT_ID,
        "brk_redirect_uri": cp.BROKER_REDIRECT_URI,
    }
    if secret.get("anchor"):
        data["X-AnchorMailbox"] = secret["anchor"]
    url = f"{cp.TOKEN_URL}?brk_client_id={cp.BROKER_CLIENT_ID}"
    try:
        resp = await http.curl_session(stateless=True).post(url, data=data, headers={"Origin": cp.TOKEN_ORIGIN},
                                                            timeout=30, **_kw(**http.hv(url)))
    except Exception as e:  # noqa: BLE001 - curl_cffi.CurlError
        raise ProviderError(502, f"Không kết nối được login.microsoftonline.com: {e}", "account", 120) from e
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = {}
    if resp.status_code != 200 or not isinstance(body, dict) or "access_token" not in body:
        err = str((body or {}).get("error") or f"HTTP {resp.status_code}")
        desc = str((body or {}).get("error_description") or "").splitlines()[:1]
        msg = f"Làm mới token Copilot thất bại: {err} {desc[0] if desc else ''}".strip()
        fatal = resp.status_code in (400, 401) and err in ("invalid_grant", "interaction_required",
                                                          "invalid_client", "unauthorized_client")
        raise ProviderError(401, msg, "account", FATAL_COOLDOWN if fatal else 120)
    new = tokens_from_response(body, secret.get("oid"), secret.get("anchor"))
    new["refresh_token"] = new["refresh_token"] or refresh  # có phản hồi không kèm refresh token mới
    return new


async def ensure_access_token(store: Any, connection: dict[str, Any], force: bool = False) -> dict[str, Any]:
    """Trả về secret có access token còn hạn, tự làm mới khi gần hết hạn (giữ khóa theo connection)."""
    cid = connection["id"]
    lock = _locks.setdefault(cid, asyncio.Lock())
    async with lock:
        secret = store.connection_secret(cid)
        now = int(time.time() * 1000)
        if not force and secret.get("access_token") and secret.get("oid") and \
                int(secret.get("expires_at") or 0) - now > REFRESH_LEAD_MS:
            return secret
        new = await refresh_tokens(secret)
        meta = dict(store.connections[cid]["meta"]) if cid in store.connections else dict(connection.get("meta") or {})
        meta.update(account_info(new))
        try:
            store.update_connection_secret(cid, new, meta)
            store.set_connection_error(cid, None)
        except Exception as exc:  # noqa: BLE001 - đĩa đầy: giữ token đã xoay trong RAM, lần sau lưu lại
            import logging
            logging.getLogger("unirouter.copilot").error("Không lưu được token Copilot đã làm mới (%s)", exc)
            c = store.connections.get(cid)
            if c is not None:
                try:
                    c["secret_enc"] = store.crypto.enc(new)
                    c["meta"] = meta
                except Exception:  # noqa: BLE001
                    pass
        return new
