"""Lưu trữ (SQLite mặc định, hoặc Postgres qua DATABASE_URL) + bộ nhớ đệm trong RAM.

Chạy 1 process duy nhất nên cache trong RAM luôn đồng bộ: mọi thay đổi từ /admin
đều đi qua Store và làm mới cache ngay. SQL viết theo cú pháp SQLite và Postgres cùng hiểu
(xem dbbackend.py).
"""
from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
import uuid
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from . import config
from .dbbackend import connect, is_postgres_url
from .providers.catalog import CODEX_RETIRED_MODELS, PRESETS, codex_base_model

PRESET_BY_ID = {p["id"]: p for p in PRESETS}

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    alias TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    base_url TEXT NOT NULL,
    models TEXT NOT NULL DEFAULT '[]',
    headers TEXT NOT NULL DEFAULT '{}',
    options TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    builtin INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS connections (
    id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL REFERENCES providers(id) ON DELETE CASCADE,
    label TEXT NOT NULL,
    secret_enc TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_used_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS combos (
    name TEXT PRIMARY KEY,
    strategy TEXT NOT NULL DEFAULT 'priority',
    targets TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    note TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    prefix TEXT NOT NULL,
    allowed_models TEXT,
    providers TEXT,
    provider_mode TEXT NOT NULL DEFAULT 'only',
    rpm INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_used_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts INTEGER NOT NULL,
    key_name TEXT,
    endpoint TEXT,
    requested_model TEXT,
    provider TEXT,
    model TEXT,
    connection TEXT,
    status INTEGER,
    latency_ms INTEGER,
    ttfb_ms INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    rtk_saved INTEGER,
    attempts INTEGER,
    error TEXT
);
CREATE INDEX IF NOT EXISTS usage_ts ON usage(ts);
CREATE TABLE IF NOT EXISTS usage_hourly (
    hour INTEGER NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    key_id TEXT NOT NULL DEFAULT '',
    endpoint TEXT NOT NULL DEFAULT '',
    key_name TEXT,
    n INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 0,
    inp INTEGER NOT NULL DEFAULT 0,
    outp INTEGER NOT NULL DEFAULT 0,
    rtk INTEGER NOT NULL DEFAULT 0,
    lat_sum INTEGER NOT NULL DEFAULT 0,
    ttfb_sum INTEGER NOT NULL DEFAULT 0,
    ttfb_n INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, provider, model, key_id, endpoint)
);
CREATE INDEX IF NOT EXISTS usage_hourly_hour ON usage_hourly(hour);
CREATE TABLE IF NOT EXISTS device_logins (
    id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    device_auth_id TEXT NOT NULL,
    user_code TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    label TEXT,
    status TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
"""

DEFAULT_SETTINGS: dict[str, Any] = {
    "rtk_enabled": True,
    "default_model": "",            # model/combo dùng khi client gửi model lạ
    "unknown_model_fallback": True,  # model lạ -> default_model thay vì báo lỗi
    "usage_retention_days": 7,
    "usage_max_rows": 50000,
    "hourly_retention_days": 90,   # thống kê tổng hợp theo giờ (nhẹ) giữ lâu hơn nhật ký thô
    "breaker_threshold": 3,
    "breaker_cooldown": 60,
    "log_errors": True,
}


def now_ms() -> int:
    return int(time.time() * 1000)


_last_created = 0
_created_lock = threading.Lock()


def created_ms() -> int:
    """Mốc tạo tăng dần nghiêm ngặt: nhiều dòng tạo trong cùng một mili giây vẫn giữ đúng thứ tự khi ORDER BY
    created_at (Postgres không đảm bảo thứ tự các dòng trùng mốc như SQLite)."""
    global _last_created
    with _created_lock:
        _last_created = max(now_ms(), _last_created + 1)
        return _last_created


# Thứ tự bảng khi chép dữ liệu (bảng cha trước). Dùng cho sao lưu Postgres -> SQLite và công cụ dbcopy.
TABLES = ("settings", "providers", "connections", "combos", "api_keys", "device_logins", "usage", "usage_hourly")
# Provider dùng phiên đăng nhập có token/cookie tự xoay: KHÔNG được chạy cùng lúc ở hai bản UniRouter.
LOGIN_TYPES = ("codex", "gemini_web", "copilot")


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


class Crypto:
    def __init__(self, key: bytes):
        self._f = Fernet(key)

    def enc(self, data: Any) -> str:
        return self._f.encrypt(json.dumps(data).encode()).decode()

    def dec(self, token: str) -> Any:
        try:
            return json.loads(self._f.decrypt(token.encode()).decode())
        except (InvalidToken, ValueError) as e:
            raise RuntimeError("Không giải mã được secret: SECRET_KEY đã đổi?") from e


class Store:
    def __init__(self, path: str, schema: str | None = None):
        """path: đường dẫn file SQLite, hoặc URL postgres:// / postgresql:// (vd Supabase Session pooler)."""
        self.lock = threading.RLock()
        self.db = connect(path, schema or config.DATABASE_SCHEMA)
        self.kind = self.db.kind
        self.db.script(SCHEMA)
        if "key_id" not in self.db.columns("usage"):  # nâng cấp DB cũ
            self.db.add_column("usage", "key_id TEXT")
        key_cols = self.db.columns("api_keys")
        if "providers" not in key_cols:
            self.db.add_column("api_keys", "providers TEXT")
        if "provider_mode" not in key_cols:
            self.db.add_column("api_keys", "provider_mode TEXT NOT NULL DEFAULT 'only'")
        self.crypto = Crypto(config.FERNET_KEY)
        self._seed()
        self._backfill_hourly()
        self.reload()

    def _backfill_hourly(self) -> None:
        """DB cũ chưa có usage_hourly: tổng hợp một lần từ nhật ký thô đang có."""
        if self.q("SELECT 1 FROM usage_hourly LIMIT 1") or not self.q("SELECT 1 FROM usage LIMIT 1"):
            return
        self.x(
            "INSERT INTO usage_hourly (hour,provider,model,key_id,endpoint,key_name,n,ok,inp,outp,rtk,lat_sum,ttfb_sum,ttfb_n) "
            "SELECT (ts/3600000)*3600000, COALESCE(provider,''), COALESCE(model,''), COALESCE(key_id,''), COALESCE(endpoint,''), "
            "MAX(key_name), COUNT(*), SUM(CASE WHEN status<400 THEN 1 ELSE 0 END), SUM(COALESCE(input_tokens,0)), "
            "SUM(COALESCE(output_tokens,0)), SUM(COALESCE(rtk_saved,0)), SUM(COALESCE(latency_ms,0)), "
            "SUM(CASE WHEN status<400 THEN COALESCE(ttfb_ms,0) ELSE 0 END), "
            "SUM(CASE WHEN status<400 AND ttfb_ms IS NOT NULL THEN 1 ELSE 0 END) FROM usage GROUP BY 1,2,3,4,5")

    # ------------------------------------------------------------------ utils
    def q(self, sql: str, args: tuple | list = ()) -> list[Any]:
        with self.lock:
            return self.db.query(sql, args)

    def x(self, sql: str, args: tuple | list = ()) -> int:
        with self.lock:
            return self.db.execute(sql, args)

    def ping(self) -> None:
        with self.lock:
            self.db.ping()

    def backup_to(self, path: str) -> None:
        """Ghi bản sao toàn bộ dữ liệu ra một file SQLite (Postgres cũng xuất ra SQLite để tải về/khôi phục)."""
        if self.kind == "sqlite":
            with self.lock:
                self.db.backup_to(path)
            return
        dst = Store(path)
        try:
            copy_data(self, dst)
        finally:
            dst.db.close()

    def _seed(self) -> None:
        # Dọn provider giọng nói của bản 1.4.x (đã bỏ tính năng chuyển chữ <-> giọng nói)
        old = [r["id"] for r in self.q("SELECT id FROM providers WHERE type IN ('azure','edge')")]
        for pid in old:
            self.x("DELETE FROM connections WHERE provider_id=?", (pid,))
            self.x("DELETE FROM providers WHERE id=?", (pid,))
        for p in PRESETS:
            exists = self.q("SELECT 1 FROM providers WHERE id=?", (p["id"],))
            if exists:
                continue
            alias = self._free_alias(p["alias"], p["id"])
            self.x(
                "INSERT INTO providers (id,alias,name,type,base_url,models,headers,options,note,enabled,builtin,created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,1,1,?)",
                (p["id"], alias, p["name"], p["type"], p["base_url"], json.dumps(p.get("models", [])),
                 json.dumps(p.get("headers", {})), json.dumps(p.get("options", {})), p.get("note", ""), created_ms()),
            )
        for k, v in DEFAULT_SETTINGS.items():
            self.x("INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO NOTHING", (k, json.dumps(v)))
        self._retire_codex_models()

    def _free_alias(self, alias: str, pid: str) -> str:
        """Alias cho provider dựng sẵn mới: nếu nguồn tùy chỉnh của người dùng đã dùng alias đó (hoặc có id trùng,
        vì client gọi được cả bằng id) thì lấy id của preset, rồi id + "-builtin". Tránh lỗi UNIQUE khi nâng cấp."""
        def taken(a: str) -> bool:
            return bool(self.q("SELECT 1 FROM providers WHERE LOWER(alias)=LOWER(?) OR LOWER(id)=LOWER(?)", (a, a)))
        for cand in (alias, pid, f"{pid}-builtin"):
            if not taken(cand):
                return cand
        return f"{pid}-{uuid.uuid4().hex[:4]}"

    def _retire_codex_models(self) -> None:
        """Bỏ model ChatGPT đã bị OpenAI ngừng hỗ trợ khỏi DB cũ, để "auto" không chọn lại rồi lỗi 400."""
        for r in self.q("SELECT id, models, options FROM providers WHERE type='codex'"):
            models = json.loads(r["models"])
            opts = json.loads(r["options"])
            kept = [m for m in models if codex_base_model(m) not in CODEX_RETIRED_MODELS]
            changed = len(kept) != len(models)
            for k in ("auto_model", "image_chat_model"):
                if isinstance(opts.get(k), str) and codex_base_model(opts[k]) in CODEX_RETIRED_MODELS:
                    opts.pop(k)
                    changed = True
            if changed:
                self.x("UPDATE providers SET models=?, options=? WHERE id=?", (json.dumps(kept), json.dumps(opts), r["id"]))

    # ------------------------------------------------------------------ cache
    def reload(self) -> None:
        with self.lock:
            self.settings = {r["key"]: json.loads(r["value"]) for r in self.q("SELECT * FROM settings")}
            self.providers: dict[str, dict[str, Any]] = {}
            self.alias_map: dict[str, str] = {}
            for r in self.q("SELECT * FROM providers ORDER BY builtin DESC, created_at"):
                p = dict(r)
                p["models"] = json.loads(p["models"])
                p["headers"] = json.loads(p["headers"])
                p["options"] = json.loads(p["options"])
                # tùy chọn mặc định mới của provider dựng sẵn (vd embedding_model) áp cho DB cũ
                preset_opts = PRESET_BY_ID.get(p["id"], {}).get("options") or {}
                p["options"] = {**{k: v for k, v in preset_opts.items() if k not in p["options"]}, **p["options"]}
                p["enabled"] = bool(p["enabled"])
                preset = PRESET_BY_ID.get(p["id"], {})
                p["signup_url"] = preset.get("signup_url", "")
                p["free"] = bool(preset.get("free"))
                self.providers[p["id"]] = p
                self.alias_map[p["alias"].lower()] = p["id"]
                self.alias_map[p["id"].lower()] = p["id"]
            self.connections: dict[str, dict[str, Any]] = {}
            for r in self.q("SELECT * FROM connections ORDER BY priority, created_at"):
                c = dict(r)
                c["meta"] = json.loads(c["meta"])
                c["enabled"] = bool(c["enabled"])
                self.connections[c["id"]] = c
            self.combos: dict[str, dict[str, Any]] = {}
            for r in self.q("SELECT * FROM combos"):
                c = dict(r)
                c["targets"] = json.loads(c["targets"])
                c["enabled"] = bool(c["enabled"])
                self.combos[c["name"].lower()] = c
            self.keys: dict[str, dict[str, Any]] = {}
            for r in self.q("SELECT * FROM api_keys"):
                k = dict(r)
                k["allowed_models"] = json.loads(k["allowed_models"]) if k["allowed_models"] else None
                k["providers"] = json.loads(k["providers"]) if k["providers"] else None
                k["enabled"] = bool(k["enabled"])
                self.keys[k["key_hash"]] = k

    def setting(self, key: str) -> Any:
        return self.settings.get(key, DEFAULT_SETTINGS.get(key))

    def set_settings(self, values: dict[str, Any]) -> None:
        for k, v in values.items():
            if k not in DEFAULT_SETTINGS:
                continue
            self.x("INSERT INTO settings (key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (k, json.dumps(v)))
        self.reload()

    # -------------------------------------------------------------- providers
    def provider_connections(self, provider_id: str) -> list[dict[str, Any]]:
        return [c for c in self.connections.values() if c["provider_id"] == provider_id]

    def upsert_provider(self, data: dict[str, Any]) -> dict[str, Any]:
        pid = str(data.get("id") or "").strip().lower()
        if not pid or not pid.replace("-", "").replace("_", "").isalnum():
            raise ValueError("id provider chỉ gồm chữ, số, - và _")
        existing = self.providers.get(pid)
        alias = str(data.get("alias") or (existing or {}).get("alias") or pid).strip().lower()
        owner = self.alias_map.get(alias)
        if owner and owner != pid:
            raise ValueError(f"alias '{alias}' đã được dùng bởi provider {owner}")
        if "/" in alias:
            raise ValueError("alias không được chứa dấu /")
        ptype = data.get("type") or (existing or {}).get("type") or "openai"
        if ptype not in ("openai", "codex", "gemini_web", "copilot"):
            raise ValueError("type phải là openai, codex, gemini_web hoặc copilot")
        models = data.get("models", (existing or {}).get("models", []))
        if isinstance(models, str):
            models = [m.strip() for m in models.replace("\n", ",").split(",") if m.strip()]
        row = (
            alias, str(data.get("name") or (existing or {}).get("name") or pid), ptype,
            str(data.get("base_url") or (existing or {}).get("base_url") or "").rstrip("/"),
            json.dumps(models), json.dumps(data.get("headers", (existing or {}).get("headers", {}))),
            json.dumps(data.get("options", (existing or {}).get("options", {}))),
            str(data.get("note", (existing or {}).get("note", ""))),
            1 if data.get("enabled", (existing or {}).get("enabled", True)) else 0,
        )
        if not row[3]:
            raise ValueError("base_url là bắt buộc")
        if existing:
            self.x("UPDATE providers SET alias=?,name=?,type=?,base_url=?,models=?,headers=?,options=?,note=?,enabled=? WHERE id=?",
                   (*row, pid))
        else:
            self.x("INSERT INTO providers (alias,name,type,base_url,models,headers,options,note,enabled,id,builtin,created_at)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?,0,?)", (*row, pid, created_ms()))
        self.reload()
        return self.providers[pid]

    def delete_provider(self, pid: str) -> None:
        p = self.providers.get(pid)
        if not p:
            raise KeyError(pid)
        if p["builtin"]:
            raise ValueError("Provider dựng sẵn chỉ tắt được, không xóa được")
        self.x("DELETE FROM connections WHERE provider_id=?", (pid,))
        self.x("DELETE FROM providers WHERE id=?", (pid,))
        self.reload()

    # ------------------------------------------------------------ connections
    def add_connection(self, provider_id: str, label: str, secret: dict[str, Any], meta: dict[str, Any] | None = None,
                       priority: int = 0) -> dict[str, Any]:
        if provider_id not in self.providers:
            raise KeyError(provider_id)
        cid = uuid.uuid4().hex[:12]
        self.x("INSERT INTO connections (id,provider_id,label,secret_enc,meta,enabled,priority,created_at) VALUES (?,?,?,?,?,1,?,?)",
               (cid, provider_id, label[:100], self.crypto.enc(secret), json.dumps(meta or {}), priority, created_ms()))
        self.reload()
        return self.connections[cid]

    def connection_secret(self, cid: str) -> dict[str, Any]:
        return self.crypto.dec(self.connections[cid]["secret_enc"])

    def update_connection_secret(self, cid: str, secret: dict[str, Any], meta: dict[str, Any] | None = None) -> None:
        with self.lock:
            c = self.connections.get(cid)
            if not c:
                return
            enc = self.crypto.enc(secret)
            if meta is not None:
                self.x("UPDATE connections SET secret_enc=?, meta=? WHERE id=?", (enc, json.dumps(meta), cid))
                c["meta"] = meta
            else:
                self.x("UPDATE connections SET secret_enc=? WHERE id=?", (enc, cid))
            c["secret_enc"] = enc

    def update_connection(self, cid: str, data: dict[str, Any]) -> None:
        c = self.connections.get(cid)
        if not c:
            raise KeyError(cid)
        label = str(data.get("label", c["label"]))[:100]
        enabled = 1 if data.get("enabled", c["enabled"]) else 0
        priority = int(data.get("priority", c["priority"]))
        self.x("UPDATE connections SET label=?, enabled=?, priority=? WHERE id=?", (label, enabled, priority, cid))
        if "api_key" in data and data["api_key"]:
            self.update_connection_secret(cid, {"api_key": str(data["api_key"]).strip()})
        if data.get("enabled"):
            self.x("UPDATE connections SET last_error=NULL WHERE id=?", (cid,))
        self.reload()

    def update_connection_meta(self, cid: str, meta: dict[str, Any]) -> None:
        with self.lock:
            c = self.connections.get(cid)
            if not c:
                return
            self.x("UPDATE connections SET meta=? WHERE id=?", (json.dumps(meta), cid))
            c["meta"] = meta

    def set_connection_error(self, cid: str, error: str | None) -> None:
        c = self.connections.get(cid)
        if not c or c.get("last_error") == error:
            return
        c["last_error"] = error
        self.x("UPDATE connections SET last_error=? WHERE id=?", (error[:500] if error else None, cid))

    def touch_connection(self, cid: str) -> None:
        c = self.connections.get(cid)
        if c:
            c["last_used_at"] = now_ms()

    def delete_connection(self, cid: str) -> None:
        self.x("DELETE FROM connections WHERE id=?", (cid,))
        self.reload()

    # ----------------------------------------------------------------- combos
    def upsert_combo(self, data: dict[str, Any]) -> None:
        name = str(data.get("name") or "").strip()
        if not name or "/" in name:
            raise ValueError("Tên combo bắt buộc và không chứa dấu /")
        strategy = data.get("strategy", "priority")
        if strategy not in ("priority", "round_robin", "least_latency", "random"):
            raise ValueError("strategy không hợp lệ")
        targets = data.get("targets") or []
        if isinstance(targets, str):
            targets = [t.strip() for t in targets.replace("\n", ",").split(",") if t.strip()]
        if not targets:
            raise ValueError("Combo cần ít nhất 1 model đích (dạng provider/model)")
        for t in targets:
            if "/" not in t:
                raise ValueError(f"'{t}' phải có dạng provider/model")
        old = data.get("old_name")
        if old and old.lower() != name.lower():
            self.x("DELETE FROM combos WHERE LOWER(name)=LOWER(?)", (old,))
        self.x("DELETE FROM combos WHERE LOWER(name)=LOWER(?)", (name,))
        self.x("INSERT INTO combos (name,strategy,targets,enabled,note,created_at) VALUES (?,?,?,?,?,?)",
               (name, strategy, json.dumps(targets), 1 if data.get("enabled", True) else 0, str(data.get("note", "")),
                created_ms()))
        self.reload()

    def delete_combo(self, name: str) -> None:
        self.x("DELETE FROM combos WHERE LOWER(name)=LOWER(?)", (name,))
        self.reload()

    # ------------------------------------------------------------------- keys
    def _key_providers(self, providers: Any, mode: Any, existing: list[str] | None = None) -> tuple[str | None, str]:
        """Chuẩn hóa danh sách nguồn (theo thứ tự ưu tiên) và chế độ của một API key.

        Nguồn đã lưu trước đó mà nay bị xóa vẫn được giữ: key "only" khi đó bị từ chối thay vì âm thầm mở rộng.
        """
        if isinstance(providers, str):
            providers = [p.strip() for p in providers.replace("\n", ",").split(",") if p.strip()]
        out: list[str] = []
        for pid in providers or []:
            pid = str(pid)
            if pid not in self.providers and pid not in (existing or []):
                raise ValueError(f"Không có nguồn '{pid}'")
            if pid not in out:
                out.append(pid)
        mode = str(mode or "only")
        if mode not in ("only", "prefer"):
            raise ValueError("provider_mode phải là only hoặc prefer")
        return (json.dumps(out) if out else None), mode

    def create_key(self, name: str, allowed_models: list[str] | None, rpm: int,
                   providers: list[str] | None = None, provider_mode: str = "only") -> str:
        prov, mode = self._key_providers(providers, provider_mode)
        raw = "sk-uni-" + secrets.token_urlsafe(32)
        self.x("INSERT INTO api_keys (id,name,key_hash,prefix,allowed_models,providers,provider_mode,rpm,enabled,created_at)"
               " VALUES (?,?,?,?,?,?,?,?,1,?)",
               (uuid.uuid4().hex[:12], name[:100], hash_key(raw), raw[:14], json.dumps(allowed_models) if allowed_models else None,
                prov, mode, max(0, int(rpm)), created_ms()))
        self.reload()
        return raw

    def update_key(self, kid: str, data: dict[str, Any]) -> None:
        row = next((k for k in self.keys.values() if k["id"] == kid), None)
        if not row:
            raise KeyError(kid)
        allowed = data.get("allowed_models", row["allowed_models"])
        if isinstance(allowed, str):
            allowed = [m.strip() for m in allowed.split(",") if m.strip()] or None
        prov, mode = self._key_providers(data.get("providers", row["providers"]),
                                         data.get("provider_mode", row["provider_mode"]), row["providers"])
        self.x("UPDATE api_keys SET name=?, allowed_models=?, providers=?, provider_mode=?, rpm=?, enabled=? WHERE id=?",
               (str(data.get("name", row["name"]))[:100], json.dumps(allowed) if allowed else None, prov, mode,
                max(0, int(data.get("rpm", row["rpm"]))), 1 if data.get("enabled", row["enabled"]) else 0, kid))
        self.reload()

    def delete_key(self, kid: str) -> None:
        self.x("DELETE FROM api_keys WHERE id=?", (kid,))
        self.reload()

    def lookup_key(self, raw: str) -> dict[str, Any] | None:
        k = self.keys.get(hash_key(raw))
        if k and k["enabled"]:
            k["last_used_at"] = now_ms()
            return k
        return None

    # ------------------------------------------------------------------ usage
    def insert_usage(self, rows: list[tuple]) -> None:
        if not rows:
            return
        # Tổng hợp theo giờ ngay lúc ghi: trang Tổng quan 24 giờ / 7 ngày đọc bảng nhỏ này thay vì quét nhật ký thô.
        agg: dict[tuple, list[int]] = {}
        names: dict[tuple, Any] = {}
        for r in rows:
            ts, key_name, endpoint, _req, provider, model, _conn, status, lat, ttfb, inp, outp, rtk, _att, _err, key_id = r
            k = ((ts // 3600_000) * 3600_000, provider or "", model or "", key_id or "", endpoint or "")
            a = agg.setdefault(k, [0] * 8)
            ok = 1 if status is not None and status < 400 else 0  # giống CASE WHEN status<400 của nhật ký thô
            a[0] += 1
            a[1] += ok
            a[2] += int(inp or 0)
            a[3] += int(outp or 0)
            a[4] += int(rtk or 0)
            a[5] += int(lat or 0)
            if ok and ttfb is not None:
                a[6] += int(ttfb)
                a[7] += 1
            names[k] = key_name
        h = "usage_hourly"
        with self.lock, self.db.transaction():
            self.db.executemany(
                "INSERT INTO usage (ts,key_name,endpoint,requested_model,provider,model,connection,status,latency_ms,ttfb_ms,"
                "input_tokens,output_tokens,rtk_saved,attempts,error,key_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            self.db.executemany(
                "INSERT INTO usage_hourly (hour,provider,model,key_id,endpoint,key_name,n,ok,inp,outp,rtk,lat_sum,ttfb_sum,ttfb_n) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(hour,provider,model,key_id,endpoint) DO UPDATE SET "
                f"key_name=COALESCE(excluded.key_name,{h}.key_name), n={h}.n+excluded.n, ok={h}.ok+excluded.ok, "
                f"inp={h}.inp+excluded.inp, outp={h}.outp+excluded.outp, rtk={h}.rtk+excluded.rtk, "
                f"lat_sum={h}.lat_sum+excluded.lat_sum, ttfb_sum={h}.ttfb_sum+excluded.ttfb_sum, "
                f"ttfb_n={h}.ttfb_n+excluded.ttfb_n",
                [(*k, names[k], *a) for k, a in agg.items()])

    def prune_usage(self) -> None:
        days = int(self.setting("usage_retention_days") or 7)
        self.x("DELETE FROM usage WHERE ts < ?", (now_ms() - days * 86400_000,))
        max_rows = int(self.setting("usage_max_rows") or 50000)
        self.x("DELETE FROM usage WHERE id <= (SELECT id FROM usage ORDER BY id DESC LIMIT 1 OFFSET ?)", (max_rows,))
        hdays = int(self.setting("hourly_retention_days") or 90)
        self.x("DELETE FROM usage_hourly WHERE hour < ?", (now_ms() - hdays * 86400_000,))
        self.flush_last_used()

    def flush_last_used(self) -> None:
        """Ghi last_used_at của key/connection xuống DB (trong RAM được cập nhật mỗi request; ghi theo lô)."""
        with self.lock:
            for k in self.keys.values():
                if k.get("last_used_at") and k.get("last_used_at") != k.get("_saved_used"):
                    self.x("UPDATE api_keys SET last_used_at=? WHERE id=?", (k["last_used_at"], k["id"]))
                    k["_saved_used"] = k["last_used_at"]
            for c in self.connections.values():
                if c.get("last_used_at") and c.get("last_used_at") != c.get("_saved_used"):
                    self.x("UPDATE connections SET last_used_at=? WHERE id=?", (c["last_used_at"], c["id"]))
                    c["_saved_used"] = c["last_used_at"]


# ---------------------------------------------------------------------- chép dữ liệu
def copy_data(src: Store, dst: Store, skip_logins: bool = False) -> dict[str, int]:
    """Chép toàn bộ dữ liệu src -> dst (SQLite <-> Postgres), XÓA dữ liệu cũ của dst. Trả về số dòng mỗi bảng.

    Secret (token, cookie, API key) được chép nguyên dạng đã mã hóa: bản đọc dst phải dùng cùng SECRET_KEY.
    skip_logins=True: bỏ tài khoản ChatGPT / Gemini Web / Copilot, vì token và cookie của chúng tự xoay, hai bản
    UniRouter cùng dùng một tài khoản sẽ làm hỏng phiên của nhau.
    """
    counts: dict[str, int] = {}
    login_pids = {r["id"] for r in src.q("SELECT id, type FROM providers") if r["type"] in LOGIN_TYPES}
    with dst.lock, dst.db.transaction():
        for table in reversed(TABLES):
            dst.x(f"DELETE FROM {table}")
        for table in TABLES:
            if skip_logins and table == "device_logins":
                counts[table] = 0
                continue
            rows = [dict(r) for r in src.q(f"SELECT * FROM {table}" + (" ORDER BY id" if table == "usage" else ""))]
            if skip_logins and table == "connections":
                rows = [r for r in rows if r["provider_id"] not in login_pids]
            counts[table] = len(rows)
            if not rows:
                continue
            have = dst.db.columns(table)
            # id của usage để bên nhận tự sinh (giữ thứ tự nhờ chèn theo id tăng dần)
            cols = [c for c in rows[0] if c in have and not (table == "usage" and c == "id")]
            dst.db.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                               [tuple(r[c] for c in cols) for r in rows])
    dst.reload()
    return counts


def open_store(target: str) -> Store:
    """Mở Store từ đường dẫn SQLite hoặc URL Postgres (dùng cho công cụ dòng lệnh)."""
    if not is_postgres_url(target) and not target.endswith((".db", ".sqlite", ".sqlite3")):
        raise ValueError(f"'{target}' không phải file .db hay URL postgres://")
    return Store(target)
