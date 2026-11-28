"""Lưu trữ: SQLite mặc định, Postgres qua DATABASE_URL (Supabase), sao lưu và chép dữ liệu giữa hai loại."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def pg_url():
    """URL Postgres cho test (TEST_DATABASE_URL). Không có thì bỏ qua test cần Postgres."""
    url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("cần TEST_DATABASE_URL để test Postgres")
    return url


@pytest.fixture()
def pg_store(pg_url):
    from tests.conftest import drop_pg_schema
    from unirouter.db import Store

    schema = "ut_" + uuid.uuid4().hex[:10]
    st = Store(pg_url, schema)
    yield st
    st.db.close()
    drop_pg_schema(pg_url, schema)


def _seed_sample(st) -> None:
    """Dữ liệu mẫu đủ các loại: key API, tài khoản ChatGPT (đăng nhập), combo, API key, nhật ký."""
    from unirouter.db import now_ms

    st.add_connection("groq", "groq-key", {"api_key": "gsk-123"})
    st.add_connection("codex", "chatgpt", {"access_token": "a", "refresh_token": "r"}, {"email": "x@y.z"})
    st.upsert_combo({"name": "Fast", "strategy": "round_robin", "targets": ["groq/llama", "cx/gpt"]})
    st.create_key("bot", None, 30)
    st.set_settings({"default_model": "Fast"})
    t = now_ms()
    st.insert_usage([(t, "bot", "chat", "Fast", "groq", "llama", "groq-key", 200, 120, 40, 10, 5, 0, 1, None, "k1"),
                     (t + 1, "bot", "chat", "Fast", "groq", "llama", "groq-key", 502, 300, None, 8, 0, 0, 2, "boom", "k1")])


def test_postgres_store_roundtrip(pg_store):
    st = pg_store
    assert st.kind == "postgres"
    _seed_sample(st)
    st.reload()
    assert "groq" in st.providers and st.providers["groq"]["models"]
    assert st.combos["fast"]["strategy"] == "round_robin"
    assert st.setting("default_model") == "Fast"
    # thứ tự provider theo preset được giữ (Postgres không đảm bảo thứ tự các dòng trùng created_at)
    from unirouter.providers.catalog import PRESETS
    assert list(st.providers)[:len(PRESETS)] == [p["id"] for p in PRESETS]
    # SUM/AVG trả int/float, không phải Decimal
    row = st.q("SELECT SUM(n) n, AVG(lat_sum) a FROM usage_hourly")[0]
    assert row["n"] == 2 and type(row["n"]) is int and isinstance(row["a"], float)
    agg = st.q("SELECT n, ok, inp, outp, ttfb_n FROM usage_hourly")[0]
    assert (agg["n"], agg["ok"], agg["inp"], agg["outp"], agg["ttfb_n"]) == (2, 1, 18, 5, 1)
    # upsert cộng dồn đúng khi ghi thêm vào cùng giờ
    from unirouter.db import now_ms
    st.insert_usage([(now_ms(), "bot", "chat", "Fast", "groq", "llama", "groq-key", 200, 10, 5, 1, 1, 0, 1, None, "k1")])
    assert st.q("SELECT SUM(n) n FROM usage_hourly")[0]["n"] == 3
    # xóa combo không phân biệt hoa thường
    st.delete_combo("FAST")
    assert "fast" not in st.combos
    # secret mã hóa đọc lại được
    cid = next(c["id"] for c in st.connections.values() if c["label"] == "groq-key")
    assert st.connection_secret(cid) == {"api_key": "gsk-123"}


def test_postgres_stats_match_sqlite(pg_store, tmp_path):
    """Cùng dữ liệu nhật ký, thống kê Tổng quan trên Postgres phải giống SQLite."""
    from unirouter.db import Store
    from unirouter.usage import UsageLog

    lite = Store(str(tmp_path / "a.db"))
    for st in (lite, pg_store):
        _seed_sample(st)
    a, b = UsageLog(lite).stats(24), UsageLog(pg_store).stats(24)
    for k in ("total", "by_model", "by_key", "series"):
        assert a[k] == b[k], k
    a1, b1 = UsageLog(lite).stats(1), UsageLog(pg_store).stats(1)
    for k in ("by_model", "series"):
        assert a1[k] == b1[k], k
    assert a1["total"]["n"] == b1["total"]["n"] == 2


def test_postgres_reconnects_after_pooler_drop(pg_store, pg_url):
    import psycopg
    st = pg_store
    pid = st.q("SELECT pg_backend_pid() p")[0]["p"]
    with psycopg.connect(pg_url, autocommit=True) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
    # kết nối cũ đã chết: câu lệnh kế tiếp tự kết nối lại (và vẫn ở đúng schema)
    assert st.q("SELECT COUNT(*) n FROM providers")[0]["n"] > 0
    assert st.q("SELECT pg_backend_pid() p")[0]["p"] != pid
    st.ping()


def test_postgres_rejects_transaction_pooler():
    from unirouter.dbbackend import PostgresDB
    with pytest.raises(RuntimeError, match="5432"):
        PostgresDB("postgresql://u:p@aws-0-ap-southeast-1.pooler.supabase.com:6543/postgres")
    with pytest.raises(ValueError):
        PostgresDB("postgresql://u:p@localhost:5432/x", "Bad-Schema")


def test_copy_sqlite_postgres_sqlite_and_backup(pg_store, tmp_path):
    from unirouter.db import Store, copy_data
    src = Store(str(tmp_path / "src.db"))
    _seed_sample(src)
    counts = copy_data(src, pg_store)
    assert counts["connections"] == 2 and counts["usage"] == 2
    assert {c["label"] for c in pg_store.connections.values()} == {"groq-key", "chatgpt"}
    assert pg_store.setting("default_model") == "Fast" and "fast" in pg_store.combos
    # bản sao từ Postgres là một file SQLite đầy đủ
    out = tmp_path / "backup.db"
    pg_store.backup_to(str(out))
    assert out.read_bytes().startswith(b"SQLite format 3")
    back = Store(str(out))
    assert {c["label"] for c in back.connections.values()} == {"groq-key", "chatgpt"}
    assert back.q("SELECT COUNT(*) n FROM usage")[0]["n"] == 2
    assert back.q("SELECT SUM(n) n FROM usage_hourly")[0]["n"] == 2
    cid = next(c["id"] for c in back.connections.values() if c["label"] == "groq-key")
    assert back.connection_secret(cid) == {"api_key": "gsk-123"}
    # nhật ký sau khi chép vẫn ghi tiếp được (id usage tự sinh không trùng)
    from unirouter.db import now_ms
    pg_store.insert_usage([(now_ms(), "bot", "chat", "x", "groq", "m", "c", 200, 1, 1, 1, 1, 0, 1, None, "k")])
    assert pg_store.q("SELECT COUNT(*) n FROM usage")[0]["n"] == 3


def test_copy_skip_logins(tmp_path):
    from unirouter.db import Store, copy_data
    src = Store(str(tmp_path / "src.db"))
    _seed_sample(src)
    dst = Store(str(tmp_path / "dst.db"))
    counts = copy_data(src, dst, skip_logins=True)
    assert counts["connections"] == 1
    assert [c["label"] for c in dst.connections.values()] == ["groq-key"]
    assert dst.keys and "fast" in dst.combos


def test_dbcopy_cli(tmp_path):
    from unirouter.db import Store
    src = tmp_path / "src.db"
    _seed_sample(Store(str(src)))
    dst = tmp_path / "dst.db"
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "SECRET_KEY")}
    run = lambda *a: subprocess.run([sys.executable, "-m", "unirouter.dbcopy", *a], cwd=tmp_path, env={**env, "PYTHONPATH": str(ROOT)},
                                    capture_output=True, text=True, timeout=60)
    r = run(str(src), str(dst), "--skip-logins")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "connections" in r.stdout and "SECRET_KEY" in r.stdout
    assert [c["label"] for c in Store(str(dst)).connections.values()] == ["groq-key"]
    # đích đã có dữ liệu: từ chối nếu không có --yes
    r = run(str(src), str(dst))
    assert r.returncode != 0 and "--yes" in (r.stdout + r.stderr)
    r = run(str(src), str(dst), "--yes")
    assert r.returncode == 0 and len(Store(str(dst)).connections) == 2
    r = run(str(src), str(tmp_path / "x.txt"))
    assert r.returncode != 0
    # gõ sai tên file nguồn: không được tạo file rỗng rồi xóa trắng ĐÍCH
    r = run(str(tmp_path / "go-sai-ten.db"), str(dst), "--yes")
    assert r.returncode != 0 and not (tmp_path / "go-sai-ten.db").exists()
    assert len(Store(str(dst)).connections) == 2
    empty = tmp_path / "empty.db"
    Store(str(empty))
    r = run(str(empty), str(dst), "--yes")
    assert r.returncode != 0 and "--allow-empty" in r.stderr
    assert len(Store(str(dst)).connections) == 2


def test_database_url_requires_secret_key(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "SECRET_KEY"}
    env.update({"DATABASE_URL": "postgresql://u:p@127.0.0.1:1/x", "DATA_DIR": str(tmp_path), "PYTHONPATH": str(ROOT)})
    r = subprocess.run([sys.executable, "-c", "import unirouter.config"], cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "SECRET_KEY" in r.stderr
    assert not (tmp_path / "secret.key").exists()


def test_render_external_url_used_as_public_url(tmp_path):
    env = {**os.environ, "RENDER_EXTERNAL_URL": "https://uni.onrender.com/", "DATA_DIR": str(tmp_path),
           "PYTHONPATH": str(ROOT)}
    env.pop("PUBLIC_URL", None)
    env.pop("DATABASE_URL", None)
    r = subprocess.run([sys.executable, "-c", "from unirouter import config; print(config.PUBLIC_URL)"], cwd=tmp_path,
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "https://uni.onrender.com"


def test_health_reports_storage(env):
    r = httpx.get(env["base"] + "/health").json()
    assert r["ok"] is True and r["storage"] == env["st"].store.kind


def test_render_sqlite_warning(env, monkeypatch):
    from unirouter import admin, config
    monkeypatch.setattr(config, "ON_RENDER", True)
    w = admin.warnings(env["st"])
    if env["st"].store.kind == "sqlite":
        assert any("DATABASE_URL" in x for x in w)
    else:
        assert not any("DATABASE_URL" in x for x in w)


def test_builtin_alias_does_not_clash_with_custom_provider(tmp_path):
    """Nâng cấp khi người dùng đã có nguồn tùy chỉnh dùng alias của preset mới: không lỗi UNIQUE, preset lấy alias khác."""
    from unirouter.db import Store
    path = str(tmp_path / "old.db")
    st = Store(path)
    st.x("DELETE FROM providers WHERE id='ms-copilot'")  # giả lập DB trước khi có preset Copilot
    st.reload()
    st.upsert_provider({"id": "cp", "name": "Proxy của tôi", "type": "openai", "base_url": "http://x/v1", "models": ["m"]})
    st.upsert_provider({"id": "copilot", "name": "copilot-server", "type": "openai", "base_url": "http://y/v1",
                        "models": ["copilot"]})
    st2 = Store(path)
    assert st2.providers["cp"]["type"] == "openai" and st2.providers["copilot"]["type"] == "openai"
    assert st2.providers["ms-copilot"]["type"] == "copilot" and st2.providers["ms-copilot"]["alias"] == "ms-copilot"
    assert st2.alias_map["cp"] == "cp"


def test_hourly_ok_ignores_missing_status(tmp_path):
    from unirouter.db import Store, now_ms
    st = Store(str(tmp_path / "a.db"))
    t = now_ms()
    st.insert_usage([(t, "k", "chat", "m", "p", "m", "c", None, 5, None, 0, 0, 0, 1, "huỷ", "k1"),
                     (t, "k", "chat", "m", "p", "m", "c", 200, 5, 2, 0, 0, 0, 1, None, "k1")])
    row = st.q("SELECT n, ok FROM usage_hourly")[0]
    raw = st.q("SELECT SUM(CASE WHEN status<400 THEN 1 ELSE 0 END) ok FROM usage")[0]
    assert (row["n"], row["ok"]) == (2, 1) and raw["ok"] == 1


def test_missing_psycopg_gives_clear_error(monkeypatch):
    import builtins

    from unirouter.dbbackend import PostgresDB
    real = builtins.__import__

    def no_psycopg(name, *a, **k):
        if name == "psycopg" or name.startswith("psycopg."):
            raise ImportError("No module named 'psycopg'")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_psycopg)
    with pytest.raises(RuntimeError, match="requirements-render.txt"):
        PostgresDB("postgresql://u:p@127.0.0.1:5432/x")
