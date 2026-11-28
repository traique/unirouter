"""Điểm khởi động: `python main.py` (Botkeep, VPS, Docker, Render đều dùng lệnh này)."""
import sys

import uvicorn

try:
    from unirouter import config
    from unirouter.app import create_app

    app = create_app()
except RuntimeError as e:  # vd sai DATABASE_URL, thiếu SECRET_KEY: báo gọn một dòng trong log của host
    print(f"UniRouter không khởi động được: {e}", file=sys.stderr)
    raise SystemExit(1) from None

if __name__ == "__main__":
    where = f"Postgres, schema {config.DATABASE_SCHEMA}" if config.DATABASE_URL else str(config.DB_PATH)
    print(f"UniRouter {config.VERSION} chạy tại http://{config.HOST}:{config.PORT}  (admin: /admin, dữ liệu: {where})")
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level=config.LOG_LEVEL, proxy_headers=True,
                forwarded_allow_ips="*", timeout_keep_alive=75, access_log=config.LOG_LEVEL == "debug")
