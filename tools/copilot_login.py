#!/usr/bin/env python3
"""Đăng nhập Microsoft Copilot trên máy cá nhân và in ra token.json để dán vào UniRouter.

Chạy trên máy CÓ màn hình (Windows, macOS, Linux desktop), không chạy trên máy chủ:

    pip install playwright
    playwright install chromium
    python copilot_login.py            # mở trình duyệt, đăng nhập Microsoft hoặc Google
    python copilot_login.py --headless # lấy lại token từ hồ sơ đã đăng nhập, không mở cửa sổ

Khi copilot.com tải xong với phiên đã đăng nhập, MSAL của trang xin token chat (scope
substrate.office.com/sydney) từ login.microsoftonline.com; script đọc phản hồi đó (access token +
refresh token + account id) rồi in JSON ra màn hình và lưu vào ./copilot-session/token.json.
Dán JSON đó vào trang quản trị UniRouter (Nguồn AI → Microsoft Copilot → Dán token). Sau đó UniRouter
tự làm mới token bằng HTTP, không cần trình duyệt nữa cho tới khi refresh token hết hạn (vài tuần tới
vài tháng tùy tài khoản).

Chuyển thể từ copilot/browser.py của Windows-Copilot-API (sums001, MIT).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

NEW_CHAT_URL = "https://copilot.com/chat"
LOGIN_HOSTS = ("login.microsoftonline.com", "login.live.com")
SESSION_DIR = Path("copilot-session")
MSA_TENANT = "84df9e7f-e9f6-40af-b435-aaaaaaaaaaaa"
# Xóa token chat đã cache trong localStorage để MSAL xin token mới qua mạng (nơi ta đọc được).
DROP_CHAT_TOKEN_JS = """
() => { let n = 0; for (const k of Object.keys(localStorage)) {
  if (k.indexOf('|accesstoken|') !== -1 && k.indexOf('substrate.office.com/sydney') !== -1) { localStorage.removeItem(k); n++; } }
  return n; }
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="Lấy token Microsoft Copilot để dán vào UniRouter")
    ap.add_argument("--headless", action="store_true", help="không mở cửa sổ (chỉ khi hồ sơ đã đăng nhập)")
    ap.add_argument("--timeout", type=int, default=300, help="giây chờ đăng nhập (mặc định 300)")
    ap.add_argument("--proxy", default=None, help="proxy cho trình duyệt, vd http://user:pass@host:port")
    args = ap.parse_args()
    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError:
        print("Thiếu Playwright. Chạy: pip install playwright && playwright install chromium", file=sys.stderr)
        return 2

    profile = SESSION_DIR / "profile"
    cookies_file = SESSION_DIR / "session_cookies.json"
    token_file = SESSION_DIR / "token.json"
    profile.mkdir(parents=True, exist_ok=True)
    captured: dict = {}

    def on_response(response) -> None:
        try:
            if "/oauth2/v2.0/token" not in response.url or response.status != 200:
                return
            form = parse_qs(response.request.post_data or "")
            if "substrate.office.com/sydney" not in (form.get("scope") or [""])[0]:
                return
            body = response.json()
            anchor = (form.get("X-AnchorMailbox") or [None])[0]  # "Oid:<oid>@<tenant>"
            if not anchor or "access_token" not in body:
                return
            oid = anchor.split(":", 1)[-1].split("@", 1)[0]
            captured.update({
                "access_token": body["access_token"],
                "refresh_token": body.get("refresh_token"),
                "oid": oid,
                "anchor": anchor,
                "expires_at": time.time() + int(body.get("expires_in", 3600)),
                "saved_at": time.time(),
            })
        except Exception:  # noqa: BLE001 - phản hồi không liên quan
            pass

    launch = {"headless": args.headless, "args": ["--disable-blink-features=AutomationControlled"],
              "ignore_default_args": ["--enable-automation"]}
    if args.proxy:
        u = urlparse(args.proxy)
        launch["proxy"] = {"server": f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")}
        if u.username:
            launch["proxy"]["username"] = u.username
        if u.password:
            launch["proxy"]["password"] = u.password

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(profile), **launch)
        try:
            # Cookie phiên (OH.SID của copilot.com, cookie đăng nhập khi không chọn "Stay signed in") bị Chromium bỏ
            # khi đóng trình duyệt: khôi phục từ lần trước như Chrome "tiếp tục nơi đã dừng".
            try:
                ctx.add_cookies(json.loads(cookies_file.read_text(encoding="utf-8")))
            except (OSError, ValueError, PlaywrightError):
                pass
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(60_000)
            page.on("response", on_response)
            if not args.headless:
                print("\nĐã mở cửa sổ copilot.com. Đăng nhập Microsoft (hoặc Google); chọn 'Yes' nếu được hỏi stay signed in.\n"
                      "Script tự kết thúc khi bắt được token, không cần bấm gì thêm.\n", file=sys.stderr)
            page.goto(NEW_CHAT_URL, wait_until="domcontentloaded")
            deadline = time.time() + args.timeout
            nudge_at, nudged = time.time() + 8, False
            on_login_since = None
            while time.time() < deadline and not captured:
                if page.is_closed():
                    break
                host = urlparse(page.url).hostname or ""
                on_login = host in LOGIN_HOSTS or (host.endswith("copilot.com") and urlparse(page.url).path.startswith("/login"))
                if on_login:
                    on_login_since = on_login_since or time.time()
                    if args.headless and time.time() - on_login_since > 10:
                        print("Hồ sơ chưa đăng nhập. Chạy lại không có --headless.", file=sys.stderr)
                        break
                    nudge_at = time.time() + 8
                else:
                    on_login_since = None
                    if not nudged and time.time() >= nudge_at:
                        nudged = True  # trang đang giữ token cache -> xóa và tải lại để MSAL xin token mới
                        try:
                            if page.evaluate(DROP_CHAT_TOKEN_JS):
                                page.reload(wait_until="domcontentloaded")
                        except PlaywrightError:
                            pass
                try:
                    page.wait_for_timeout(500)
                except PlaywrightError:
                    break
            try:
                cookies = [c for c in ctx.cookies() if c.get("expires", -1) == -1]
                cookies_file.write_text(json.dumps(cookies), encoding="utf-8")
            except (PlaywrightError, OSError):
                pass
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass

    if not captured.get("access_token"):
        print("Không bắt được token (đóng cửa sổ, hết giờ, hoặc chưa đăng nhập xong). Chạy lại.", file=sys.stderr)
        return 1
    token_file.write_text(json.dumps(captured, indent=2), encoding="utf-8")
    try:
        token_file.chmod(0o600)
    except OSError:
        pass
    print(f"\nĐã lưu {token_file}. Dán nội dung dưới đây vào UniRouter (Nguồn AI → Microsoft Copilot → Dán token):\n",
          file=sys.stderr)
    print(json.dumps(captured, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
