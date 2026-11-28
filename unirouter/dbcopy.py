"""Chép dữ liệu UniRouter giữa SQLite và Postgres (Supabase).

    python -m unirouter.dbcopy NGUỒN ĐÍCH [--skip-logins] [--yes]

NGUỒN và ĐÍCH là file .db (SQLite, vd bản sao tải từ Cài đặt → Tải bản sao dữ liệu) hoặc URL postgres://.
Dữ liệu cũ ở ĐÍCH bị thay toàn bộ. Ví dụ:

    # khôi phục bản sao vào Supabase (bản Render)
    python -m unirouter.dbcopy unirouter-20261128-1200.db "postgresql://postgres.abc:MATKHAU@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"

    # mang nguồn, combo, API key từ Botkeep sang Render nhưng KHÔNG mang tài khoản ChatGPT/Gemini/Copilot
    python -m unirouter.dbcopy botkeep.db "postgresql://..." --skip-logins

Token, cookie, API key được chép nguyên dạng đã mã hóa: bản UniRouter dùng ĐÍCH phải đặt cùng SECRET_KEY với bản
đã tạo NGUỒN. Schema Postgres lấy từ DATABASE_SCHEMA (mặc định "unirouter").
"""
from __future__ import annotations

import argparse
import os
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m unirouter.dbcopy", description="Chép dữ liệu UniRouter giữa SQLite và Postgres")
    ap.add_argument("source", help="file .db hoặc URL postgres://")
    ap.add_argument("dest", help="file .db hoặc URL postgres://")
    ap.add_argument("--skip-logins", action="store_true",
                    help="bỏ tài khoản ChatGPT / Gemini Web / Copilot (không dùng chung một tài khoản ở hai bản)")
    ap.add_argument("--yes", action="store_true", help="đồng ý ghi đè khi ĐÍCH đã có tài khoản hoặc API key")
    ap.add_argument("--allow-empty", action="store_true", help="vẫn chép khi NGUỒN không có tài khoản, key hay combo nào")
    args = ap.parse_args(argv)

    # Công cụ chỉ chép bản mã hóa, không cần giải mã: đặt khóa tạm để không sinh data/secret.key và không bị
    # kiểm tra "DATABASE_URL cần SECRET_KEY" của app.
    os.environ["SECRET_KEY"] = os.environ.get("SECRET_KEY") or "dbcopy-khong-giai-ma"
    os.environ.pop("DATABASE_URL", None)
    from .db import copy_data, open_store
    from .dbbackend import is_postgres_url

    if args.source == args.dest:
        print("NGUỒN và ĐÍCH trùng nhau", file=sys.stderr)
        return 2
    if not is_postgres_url(args.source) and not os.path.isfile(args.source):
        # sqlite3 tự tạo file rỗng nếu gõ sai tên: chép file rỗng đó sẽ xóa sạch ĐÍCH
        print(f"Không thấy file nguồn '{args.source}'", file=sys.stderr)
        return 2
    try:
        src = open_store(args.source)
        if not src.connections and not src.keys and not src.combos and not args.allow_empty:
            print("NGUỒN không có tài khoản, API key hay combo nào; chép sẽ xóa trắng ĐÍCH. Kiểm tra lại đường dẫn, "
                  "hoặc thêm --allow-empty nếu đúng là muốn vậy.", file=sys.stderr)
            return 1
        dst = open_store(args.dest)
    except (ValueError, RuntimeError) as e:
        print(f"Lỗi: {e}", file=sys.stderr)
        return 2
    if (dst.connections or dst.keys) and not args.yes:
        print(f"ĐÍCH đã có {len(dst.connections)} tài khoản và {len(dst.keys)} API key. Thêm --yes để ghi đè toàn bộ.",
              file=sys.stderr)
        return 1
    counts = copy_data(src, dst, skip_logins=args.skip_logins)
    print("Đã chép:", ", ".join(f"{t} {n}" for t, n in counts.items()))
    if args.skip_logins:
        print("Đã bỏ tài khoản ChatGPT / Gemini Web / Copilot: đăng nhập lại bằng tài khoản khác ở bản đích.")
    print("Nhớ: bản UniRouter dùng ĐÍCH phải đặt cùng SECRET_KEY với bản đã tạo NGUỒN, nếu không sẽ không giải mã "
          "được token và API key.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
