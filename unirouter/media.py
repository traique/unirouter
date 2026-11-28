"""Ảnh đầu vào dùng chung cho các provider: giải mã data: URL, tải URL công khai (chống SSRF).

Trước đây Codex và Gemini Web mỗi nơi tự có bản riêng; Copilot cũng cần nên gom về đây.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import ipaddress
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

from . import http

MIME_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp", "image/gif": "gif",
            "image/heic": "heic", "image/heif": "heif", "image/bmp": "bmp"}


def sniff_mime(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"GIF8":
        return "image/gif"
    return "image/png"


def decode_data_url(url: str) -> tuple[str, bytes] | None:
    """data:image/...;base64,... -> (content-type, bytes). None nếu không phải ảnh base64 hợp lệ."""
    head, sep, data = url.partition(",")
    if not sep or not head.startswith("data:") or ";base64" not in head:
        return None
    ctype = head[5:].split(";")[0].strip().lower() or "image/png"
    if not ctype.startswith("image/"):
        return None
    try:
        raw = base64.b64decode(data, validate=False)
    except (binascii.Error, ValueError):
        return None
    return (ctype, raw) if raw else None


async def is_public_url(url: str) -> bool:
    """Chống SSRF: chỉ tải ảnh từ địa chỉ IP công khai."""
    import socket
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 443,
                                                             type=socket.SOCK_STREAM)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global:
                return False
        return bool(infos)
    except Exception:
        return False


async def download_image(url: str, max_bytes: int = 10 * 1024 * 1024) -> tuple[str, bytes] | None:
    """Tải ảnh từ URL công khai (chống SSRF). Trả (content-type, bytes) hoặc None nếu không tải được."""
    try:
        if not await is_public_url(url):
            return None
        async with http.client().stream("GET", url, timeout=15, follow_redirects=False) as resp:
            # Chống DNS rebinding: kiểm tra lại IP thực sự đã kết nối (không tin lần phân giải trước)
            stream = resp.extensions.get("network_stream")
            peer = stream.get_extra_info("server_addr") if stream is not None else None
            if peer and not ipaddress.ip_address(peer[0]).is_global and not http.via_proxy():
                return None
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if resp.status_code >= 300 or not ctype.startswith("image/"):
                return None
            data = bytearray()
            async for chunk in resp.aiter_bytes():
                data.extend(chunk)
                if len(data) > max_bytes:
                    return None
        return ctype, bytes(data)
    except Exception:
        return None


async def load_image(url: str, max_bytes: int) -> tuple[str, bytes] | None:
    """data: hoặc http(s) -> (content-type, bytes); None nếu không đọc được hoặc quá lớn."""
    if url.startswith("data:"):
        got = decode_data_url(url)
    elif url.startswith(("http://", "https://")):
        got = await download_image(url, max_bytes)
    else:
        return None
    if not got or len(got[1]) > max_bytes:
        return None
    return got


class UploadCache:
    """Cache mã file đã upload theo sha256 nội dung ảnh.

    Bot gửi lại cả lịch sử mỗi lượt nên ảnh cũ không phải upload lại. Cùng một ảnh đang upload dở thì
    các request khác chờ chung một lần upload (request bị hủy không hủy upload mà request khác đang chờ).
    """

    def __init__(self, max_items: int = 512):
        self.max_items = max_items
        self._cache: OrderedDict[str, tuple[Any, float]] = OrderedDict()  # sha256 -> (giá trị, hết hạn epoch)
        self._pending: dict[str, asyncio.Task] = {}

    def clear(self) -> None:
        self._cache.clear()

    async def get(self, data: bytes, upload: Callable[[], Awaitable[Any]], ttl: Callable[[Any], float]) -> Any:
        key = hashlib.sha256(data).hexdigest()
        hit = self._cache.get(key)
        if hit and hit[1] > time.time():
            self._cache.move_to_end(key)
            return hit[0]
        task = self._pending.get(key)
        if task is None:
            task = asyncio.ensure_future(upload())
            self._pending[key] = task
            # đánh dấu đã đọc lỗi để không bị log "exception was never retrieved" khi mọi request chờ đã hủy
            task.add_done_callback(lambda t: (self._pending.pop(key, None), t.cancelled() or t.exception()))
        value = await asyncio.shield(task)
        self._cache[key] = (value, time.time() + ttl(value))
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)
        return value
