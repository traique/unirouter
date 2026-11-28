"""Ghi log sử dụng theo lô (giảm ghi đĩa) + thống kê cho dashboard."""
from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from . import images
from .db import Store, now_ms


class UsageLog:
    def __init__(self, store: Store):
        self.store = store
        self.queue: list[tuple] = []
        self.task: asyncio.Task | None = None
        self.started = time.time()
        self.total = 0

    def add(self, **row: Any) -> None:
        self.total += 1
        self.queue.append((
            now_ms(), row.get("key_name"), row.get("endpoint"), row.get("requested_model"), row.get("provider"),
            row.get("model"), row.get("connection"), row.get("status"), row.get("latency_ms"), row.get("ttfb_ms"),
            row.get("input_tokens"), row.get("output_tokens"), row.get("rtk_saved"), row.get("attempts"),
            (row.get("error") or None) and str(row["error"])[:500], row.get("key_id"),
        ))
        if len(self.queue) > 500:
            try:  # đang trong event loop: ghi ở thread riêng; ngoài loop (test, công cụ) thì ghi luôn
                asyncio.get_running_loop().create_task(self.aflush())
            except RuntimeError:
                self.flush()

    def flush(self) -> None:
        rows, self.queue = self.queue, []
        if rows:
            try:
                self.store.insert_usage(rows)
            except Exception as e:  # pragma: no cover
                print(f"[usage] ghi log lỗi: {e}")

    async def aflush(self) -> None:
        """Như flush() nhưng ghi DB trong thread riêng: Postgres ở xa (Supabase) không làm chậm request đang chạy."""
        rows, self.queue = self.queue, []
        if rows:
            try:
                await asyncio.to_thread(self.store.insert_usage, rows)
            except Exception as e:  # pragma: no cover
                print(f"[usage] ghi log lỗi: {e}")

    async def run(self) -> None:
        tick = 0
        while True:
            await asyncio.sleep(3)
            await self.aflush()
            tick += 1
            if tick % 20 == 0:  # ~1 phút: ghi mốc "dùng gần nhất" của key/tài khoản
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.store.flush_last_used)
            if tick % 1200 == 1:  # ~1 giờ
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.store.prune_usage)
                with contextlib.suppress(Exception):
                    images.cleanup()

    def start(self) -> None:
        self.task = asyncio.create_task(self.run())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.task
        self.flush()

    def stats(self, hours: int = 24) -> dict[str, Any]:
        """Thống kê cho Tổng quan. Khoảng dài (>6 giờ) đọc bảng usage_hourly tổng hợp sẵn (nhanh, giữ 90 ngày);
        khoảng ngắn đọc nhật ký thô theo ô 5 phút. Gọi aflush()/flush() trước để có cả request vừa xong; hàm này
        chỉ đọc nên chạy được trong thread (asyncio.to_thread) mà không tranh hàng đợi với add()."""
        q = self.store.q
        if hours > 6:
            bucket = 3600_000
            since = (now_ms() // bucket) * bucket - hours * bucket + bucket  # đủ `hours` ô giờ, kể cả giờ hiện tại
            total = q("SELECT COALESCE(SUM(n),0) n, SUM(ok) ok, SUM(inp) inp, SUM(outp) outp, SUM(rtk) rtk, "
                      "CASE WHEN SUM(n)>0 THEN SUM(lat_sum)*1.0/SUM(n) END lat FROM usage_hourly WHERE hour>=?", (since,))[0]
            by_model = q("SELECT provider, model, SUM(n) n, SUM(ok) ok, SUM(inp) inp, SUM(outp) outp, "
                         "CASE WHEN SUM(ttfb_n)>0 THEN SUM(ttfb_sum)*1.0/SUM(ttfb_n) END ttfb FROM usage_hourly "
                         "WHERE hour>=? AND provider<>'' GROUP BY provider, model ORDER BY n DESC LIMIT 30", (since,))
            by_key = q("SELECT MAX(key_name) key_name, SUM(n) n, SUM(inp+outp) tok FROM usage_hourly WHERE hour>=? "
                       "GROUP BY key_id ORDER BY n DESC LIMIT 20", (since,))
            series = q("SELECT hour b, SUM(n) n, SUM(n-ok) err, SUM(inp+outp) tok FROM usage_hourly WHERE hour>=? "
                       "GROUP BY hour ORDER BY hour", (since,))
        else:
            bucket = 300_000
            since = now_ms() - hours * 3600_000
            ok = "SUM(CASE WHEN status<400 THEN 1 ELSE 0 END)"
            total = q(f"SELECT COUNT(*) n, {ok} ok, SUM(COALESCE(input_tokens,0)) inp, "
                      "SUM(COALESCE(output_tokens,0)) outp, SUM(COALESCE(rtk_saved,0)) rtk, AVG(latency_ms) lat "
                      "FROM usage WHERE ts>=?", (since,))[0]
            by_model = q(f"SELECT provider, model, COUNT(*) n, {ok} ok, SUM(COALESCE(input_tokens,0)) inp, "
                         "SUM(COALESCE(output_tokens,0)) outp, AVG(CASE WHEN status<400 THEN ttfb_ms END) ttfb "
                         "FROM usage WHERE ts>=? AND provider IS NOT NULL GROUP BY provider, model ORDER BY n DESC LIMIT 30",
                         (since,))
            by_key = q("SELECT key_name, COUNT(*) n, SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)) tok "
                       "FROM usage WHERE ts>=? GROUP BY key_name ORDER BY n DESC LIMIT 20", (since,))
            series = q(f"SELECT (ts/{bucket})*{bucket} b, COUNT(*) n, SUM(CASE WHEN status>=400 THEN 1 ELSE 0 END) err, "
                       "SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)) tok FROM usage WHERE ts>=? GROUP BY b ORDER BY b",
                       (since,))
        recent = q("SELECT * FROM usage ORDER BY id DESC LIMIT 60")
        return {
            "hours": hours,
            "uptime_s": int(time.time() - self.started),
            "total": dict(total),
            "by_model": [dict(r) for r in by_model],
            "by_key": [dict(r) for r in by_key],
            "series": [dict(r) for r in series],
            "bucket_ms": bucket,
            "recent": [dict(r) for r in recent],
        }
