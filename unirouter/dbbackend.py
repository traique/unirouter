"""Lớp kết nối cơ sở dữ liệu: SQLite (mặc định, một file trên đĩa) hoặc Postgres (đặt DATABASE_URL, vd Supabase).

Store viết SQL một lần theo cú pháp hai bên cùng hiểu, tham số dùng dấu `?`. Lớp này:
  - đổi `?` thành `%s` cho Postgres,
  - đổi kiểu cột trong schema (INTEGER -> BIGINT vì mốc thời gian tính bằng mili giây vượt int4),
  - trả mỗi hàng dạng đọc được bằng r["cột"] và dict(r),
  - với Postgres: tạo bảng trong schema riêng (mặc định "unirouter") để không lẫn với bảng khác trong cùng project
    Supabase và không bị lộ qua Data API (Supabase chỉ mở schema public), tự kết nối lại khi pooler cắt kết nối rỗi.

psycopg chỉ được import khi dùng Postgres, nên bản chạy SQLite (Botkeep, VPS) không cần cài thêm gì.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def is_postgres_url(value: str) -> bool:
    return value.startswith(("postgres://", "postgresql://"))


def connect(target: str, schema: str = "unirouter") -> SQLiteDB | PostgresDB:
    return PostgresDB(target, schema) if is_postgres_url(target) else SQLiteDB(target)


class SQLiteDB:
    kind = "sqlite"

    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._tx = False

    def query(self, sql: str, args: Sequence[Any] = ()) -> list[Any]:
        return self.conn.execute(sql, tuple(args)).fetchall()

    def execute(self, sql: str, args: Sequence[Any] = ()) -> int:
        return self.conn.execute(sql, tuple(args)).rowcount

    def executemany(self, sql: str, rows: list[Sequence[Any]]) -> None:
        self.conn.executemany(sql, rows)

    def script(self, schema: str) -> None:
        self.conn.executescript(schema)

    def columns(self, table: str) -> set[str]:
        return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}

    def add_column(self, table: str, coldef: str) -> None:
        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {coldef}")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._tx:  # lồng nhau: để giao dịch ngoài cùng quyết định
            yield
            return
        self.conn.execute("BEGIN")
        self._tx = True
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")
        finally:
            self._tx = False

    def backup_to(self, path: str) -> None:
        dst = sqlite3.connect(path)
        try:
            self.conn.backup(dst)
        finally:
            dst.close()

    def ping(self) -> None:
        self.conn.execute("SELECT 1").fetchone()

    def close(self) -> None:
        self.conn.close()


def _pg_schema_sql(schema: str) -> str:
    """Schema viết cho SQLite -> Postgres: cột số nguyên thành BIGINT, khóa tự tăng thành BIGSERIAL."""
    out = schema.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    return re.sub(r"\bINTEGER\b", "BIGINT", out)


def _pg_sql(sql: str) -> str:
    # SQL trong UniRouter không có dấu ? hay % nằm trong chuỗi hằng, nên đổi thẳng là an toàn.
    return sql.replace("%", "%%").replace("?", "%s")


class PostgresDB:
    kind = "postgres"

    def __init__(self, url: str, schema: str = "unirouter"):
        if not _SCHEMA_NAME.match(schema):
            raise ValueError("DATABASE_SCHEMA chỉ gồm chữ thường, số và dấu _")
        try:
            port = urlsplit(url).port
        except ValueError:
            port = None
        if port == 6543:
            # Transaction pooler của Supabase không giữ được search_path giữa các câu lệnh.
            raise RuntimeError("DATABASE_URL đang trỏ tới Transaction pooler (cổng 6543). Dùng Session pooler "
                               "(cổng 5432) trong nút Connect của Supabase.")
        self.url = url
        self.schema = schema
        self._tx = False
        self.conn: Any = None
        self._connect()

    def _connect(self) -> None:
        try:
            import psycopg
            from psycopg.adapt import Loader
            from psycopg.rows import dict_row
        except ImportError as e:
            raise RuntimeError("Đặt DATABASE_URL thì cần thư viện psycopg: pip install -r requirements-render.txt "
                               "(hoặc pip install \"psycopg[binary]\")") from e

        class _Number(Loader):
            """numeric (SUM/AVG) -> int hoặc float thay cho Decimal, để JSON và phép tính giống SQLite."""

            def load(self, data: Any) -> int | float:
                s = bytes(data).decode()
                try:
                    return int(s)
                except ValueError:
                    return float(s)

        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row, prepare_threshold=None,
                                   connect_timeout=10, keepalives=1, keepalives_idle=30, keepalives_interval=10,
                                   keepalives_count=3, application_name="unirouter")
        except psycopg.Error as e:
            detail = " ".join(str(e).split())[:300]  # gộp thông báo nhiều dòng của libpq thành một dòng
            raise RuntimeError(f"Không kết nối được Postgres ({type(e).__name__}): {detail}. Kiểm tra "
                               "DATABASE_URL, mật khẩu (ký tự đặc biệt phải mã hóa URL) và project Supabase có đang "
                               "bị tạm dừng không.") from e
        conn.adapters.register_loader("numeric", _Number)
        conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"')
        conn.execute(f'SET search_path TO "{self.schema}"')
        try:
            conn.execute("SET statement_timeout = 30000")
        except psycopg.Error:
            pass
        self.conn = conn

    def _run(self, fn: Any) -> Any:
        """Chạy một thao tác; kết nối bị pooler/mạng cắt thì kết nối lại và thử đúng một lần (ngoài giao dịch)."""
        import psycopg

        for attempt in (0, 1):
            try:
                if self.conn is None or self.conn.closed or self.conn.broken:
                    self._connect()
                return fn(self.conn)
            except (psycopg.OperationalError, psycopg.InterfaceError):
                if attempt or self._tx:
                    raise
                self._connect()
        return None  # pragma: no cover

    def query(self, sql: str, args: Sequence[Any] = ()) -> list[Any]:
        return self._run(lambda c: c.execute(_pg_sql(sql), tuple(args)).fetchall())

    def execute(self, sql: str, args: Sequence[Any] = ()) -> int:
        return self._run(lambda c: c.execute(_pg_sql(sql), tuple(args)).rowcount)

    def executemany(self, sql: str, rows: list[Sequence[Any]]) -> None:
        def go(c: Any) -> None:
            with c.cursor() as cur:
                cur.executemany(_pg_sql(sql), rows)
        self._run(go)

    def script(self, schema: str) -> None:
        for stmt in _pg_schema_sql(schema).split(";"):
            if stmt.strip():
                self._run(lambda c, s=stmt: c.execute(s))

    def columns(self, table: str) -> set[str]:
        rows = self.query("SELECT column_name FROM information_schema.columns "
                          "WHERE table_schema = current_schema() AND table_name = ?", (table,))
        return {r["column_name"] for r in rows}

    def add_column(self, table: str, coldef: str) -> None:
        self.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {_pg_schema_sql(coldef)}")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._tx:
            yield
            return
        if self.conn is None or self.conn.closed or self.conn.broken:
            self._connect()
        self._tx = True
        try:
            with self.conn.transaction():
                yield
        finally:
            self._tx = False

    def backup_to(self, path: str) -> None:  # pragma: no cover - Store.backup_to tự chép sang SQLite
        raise NotImplementedError

    def ping(self) -> None:
        self.query("SELECT 1")

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
