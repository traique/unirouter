"""Đối tượng dùng chung của ứng dụng (khởi tạo một lần)."""
from __future__ import annotations

from . import config
from .db import Store
from .health import Health, RateLimiter
from .keepalive import Keepalive
from .providers import codex_auth, copilot_auth, gemini_web_auth
from .providers.codex import CodexProvider
from .providers.copilot import CopilotProvider
from .providers.gemini_web import GeminiWebProvider
from .providers.openai_compat import OpenAICompatProvider
from .router import Router
from .usage import UsageLog


class AppState:
    def __init__(self, db_path: str | None = None):
        self.store = Store(str(db_path or config.DATABASE_URL or config.DB_PATH))
        self.health = Health(threshold=int(self.store.setting("breaker_threshold")),
                             cooldown=float(self.store.setting("breaker_cooldown")))
        copilot_auth.configure(config.COPILOT_PROXY or None)
        self.providers = {"openai": OpenAICompatProvider(self._learn_option), "codex": CodexProvider(self.store),
                          "gemini_web": GeminiWebProvider(self.store, config.GEMINI_WEB_PROXY or None),
                          "copilot": CopilotProvider(self.store)}
        self.router = Router(self.store, self.providers, self.health)
        self.usage = UsageLog(self.store)
        self.keepalive = Keepalive(self.store)
        self.limiter = RateLimiter()

    def _learn_option(self, provider_id: str, key: str, value) -> None:
        p = self.store.providers.get(provider_id)
        if p is not None:
            try:
                self.store.upsert_provider({"id": provider_id, "options": {**(p.get("options") or {}), key: value}})
            except Exception:
                pass

    def forget_connection(self, cid: str) -> None:
        """Dọn trạng thái RAM của một connection đã xóa (health, khóa, cache token)."""
        self.health.reset(cid)
        codex_auth.forget(cid)
        gemini_web_auth.forget(cid)
        copilot_auth.forget(cid)
        self.providers["copilot"].forget(cid)

    def apply_settings(self) -> None:
        self.health.threshold = int(self.store.setting("breaker_threshold"))
        self.health.cooldown = float(self.store.setting("breaker_cooldown"))
