# Kế hoạch tối ưu và nâng cấp UniRouter (kèm tích hợp Microsoft Copilot)

Ngày lập: 2026-11-28. Bản hiện tại: 1.5.3. Bộ test: 100/100 pass (14 giây).

## 1. Đánh giá hiện trạng

**Kiến trúc hiện tại** (khoảng 9.300 dòng, Python 3.11+, FastAPI, SQLite, một tiến trình):

| Lớp | File | Nhận xét |
|---|---|---|
| Lõi định tuyến | `router.py`, `health.py` | Chắc, có test. Hai vòng lặp `open()` và `call()` lặp lại ~70 dòng giống nhau. |
| Provider | `providers/{openai_compat,codex,gemini_web}.py` | Giao diện `Provider` sạch, dễ thêm nguồn mới. Codex và Gemini Web mỗi cái tự có session curl_cffi và `_locks` riêng. |
| Phiên đăng nhập | `codex_auth.py`, `gemini_web_auth.py`, `keepalive.py` | Mẫu "secret mã hóa trong connection + keepalive định kỳ" đã chứng minh hoạt động tốt, tái dùng được cho Copilot. |
| API | `api.py`, `formats/*` | Ba chuẩn API chuyển đổi qua một luồng Event nội bộ. Tốt. |
| Quản trị | `admin.py` (905 dòng), `admin.html` (1.361 dòng: 320 CSS + 862 JS) | Một file HTML duy nhất, không build step. Đã bắt đầu khó bảo trì. |
| Vận hành | `main.py`, `Dockerfile` | Không có CI, không có lint/type check, Docker chạy bằng root, không có HEALTHCHECK. |

**Điểm mạnh cần giữ:** một tiến trình, một file SQLite, ít RAM, không build step, test chạy với upstream giả lập và SDK thật.

**Vấn đề đã thấy khi đọc code:**

1. `Health.conns`, `Health.targets`, `RateLimiter.windows`, `_locks` (codex, gemini) là dict trong RAM không bao giờ dọn. App chạy lâu với nhiều key/connection bị xóa sẽ rò rỉ nhẹ.
2. `Router.open()` và `Router.call()` trùng logic chọn tài khoản, xử lý lỗi, dựng thông báo. Sửa một chỗ dễ quên chỗ kia.
3. `touch_connection()` và `lookup_key()` chỉ cập nhật `last_used_at` trong RAM, ghi xuống DB lúc prune. Restart là mất mốc dùng gần nhất.
4. Không có giới hạn kích thước body request. Một client gửi 100 MB JSON sẽ được đọc hết vào RAM.
5. `usage` chỉ lưu thô theo request, thống kê 24 giờ tính bằng SQL mỗi lần mở trang Tổng quan. Ổn với 50.000 dòng, chậm dần nếu nâng `usage_max_rows`.
6. Không có CI. Lỗi import, lỗi test chỉ phát hiện khi chạy tay.
7. Docker chạy root, không có `HEALTHCHECK`, không có docker-compose mẫu.
8. `gemini_web.py` và `codex.py` đều có mã tải ảnh và cache riêng. Copilot cũng cần ảnh đầu vào: nên gom về một module.
9. Mỗi provider "web" (Gemini, sắp tới Copilot) tự xử lý "gom messages thành một prompt". Chỉ có `messages_text()` dùng chung, chưa có cách bơm system prompt kiểu nhất quán.
10. Token ước lượng bằng `len // 4` cho mọi provider web. Chấp nhận được, nhưng nên ghi rõ trong thống kê là "ước lượng".

## 2. Đánh giá copilot-server (1823616178/copilot-server)

Repo này là fork của `sums001/Windows-Copilot-API`, MIT, commit mới nhất 2026-11-01, khoảng 2.600 dòng Python.

**Cách hoạt động:**

- Chat qua WebSocket SignalR tới `wss://substrate.office.com/m365Copilot/Chathub/<oid>@<tenant>`, xác thực bằng access token MSAL (scope `substrate.office.com/sydney`).
- Access token sống ~8 giờ, có refresh token. Làm mới bằng một POST thuần HTTP tới `login.microsoftonline.com` (giống hệt cơ chế Codex của UniRouter). Refresh token cũng xoay.
- Đăng nhập lần đầu bắt buộc qua trình duyệt (Playwright) để bắt token từ response của MSAL. Sau đó không cần trình duyệt nữa; `token.json` chép được sang máy chủ headless.
- Ba chế độ "model": quick / auto / deep, chỉ khác trường `tone` trong frame chat. Deep có stream "thinking summary".
- Nhận ảnh đầu vào (upload trước rồi gắn vào frame), tạo ảnh (trả về URL https), tìm kiếm web sẵn (plugin BingWebSearch).
- Giới hạn thực tế: một tài khoản không chịu được request đồng thời, phải xếp hàng tuần tự; khoảng 12-15 request/phút là bắt đầu lỗi 502; có quota theo ngày.

**Phần tái dùng được (gần như nguyên văn, giữ bản quyền MIT):**

| Của copilot-server | Vào UniRouter | Ghi chú |
|---|---|---|
| `copilot/protocol.py` (hằng số, `chat_frame`, `TurnParser`, `split_records`, upload form) | `providers/copilot_protocol.py` | Giữ nguyên, chỉ bỏ `os.environ` cho license (đưa vào options của provider). |
| `copilot/auth.py` (`refresh_auth`, `auth_from_token_response`) | `providers/copilot_auth.py` | Viết lại dạng async với curl_cffi `AsyncSession`, lưu vào secret của connection thay vì file. |
| `copilot/driver.py` (vòng đọc WS) | `providers/copilot.py` | Viết lại async: curl_cffi 0.17 có `AsyncSession.ws_connect()` và `AsyncWebSocket.recv(timeout=)`, không cần vòng `select()` thủ công như bản sync. |
| `server/reasoning.py` (map effort → tone) | `providers/copilot.py` | Gộp với cách đặt hậu tố `-low/-high` sẵn có của Codex. |
| `copilot/browser.py` | `tools/copilot_login.py` (script chạy trên máy cá nhân) | Playwright **không** đưa vào `requirements.txt`; chỉ cần trên máy người dùng để lấy token một lần. |
| `tests/fixtures/*.json`, `tests/test_stream.py`, `test_reasoning.py` | `tests/` | Chuyển sang mock WebSocket trong `mock_upstream.py`. |

**Phần không lấy:** `server/api.py`, `ratelimit.py`, `streaming.py`, `images.py`, `openai_format.py`, `schemas.py`. UniRouter đã có tương đương tốt hơn (router, rate limit theo key, chống SSRF khi tải ảnh, writer cho ba chuẩn API).

## 3. Thiết kế tích hợp Copilot vào UniRouter

**Provider mới `type = "copilot"`, alias `cp`**, preset trong `catalog.py`:

```
id: ms-copilot · name: "Microsoft Copilot (tài khoản)" · base_url: https://copilot.com
models: copilot-auto, copilot-quick, copilot-deep   (giả lập mode, không phải model thật)
options: license ("Premium"|"Free"), include_reasoning (true), max_concurrency (1)
```

**Đăng nhập, ba cách, giống mẫu ChatGPT hiện có:**

1. **Dán token.json** (chính): người dùng chạy `python tools/copilot_login.py` trên máy mình (mở trình duyệt, đăng nhập Microsoft hoặc Google), script in ra JSON để dán vào `/admin`. Script này là `browser.py` của copilot-server rút gọn, phụ thuộc Playwright chỉ trên máy người dùng.
2. **Dán refresh token**: nếu có sẵn refresh token và oid (từ token.json cũ), chỉ cần dán hai trường. Access token được mint ngay bằng `refresh_auth`.
3. **Nhập từ copilot-server đang chạy**: dán nguyên `session/token.json` của bản copilot-server cũ. Cùng định dạng với cách 1.

Secret lưu trong connection: `{access_token, refresh_token, oid, anchor, expires_at, refreshed_at}`. Meta: `{oid rút gọn, license}`.

**Keepalive:** thêm nhánh `copilot` trong `keepalive.py`: refresh khi access token còn dưới 30 phút (token sống 8 giờ), ghi `refreshed_at`. Refresh token bị từ chối thì đánh dấu `_dead_refresh` như Codex, báo đỏ trong admin với nút "Dán token mới".

**Luồng chat (`CopilotProvider.open`):**

1. Có tools → `ProviderError(scope="target")` để router chuyển nguồn (thêm `"copilot"` vào `Router.NO_TOOL_TYPES`).
2. Gom messages thành một prompt bằng `messages_text()` (dùng chung với Gemini Web). Ảnh đầu vào: tải và kiểm tra bằng `download_image()` sẵn có (chống SSRF), upload lên `UploadFile`, gắn vào `messageAnnotations`. Giới hạn 4 ảnh, 20 MB.
3. Chọn tone từ model (`copilot-quick|auto|deep`) hoặc hậu tố `-low/-medium/-high` hoặc `reasoning_effort` trong body, theo bảng của `reasoning.py`.
4. Lấy khóa `asyncio.Semaphore(max_concurrency)` theo connection: request thứ hai cùng tài khoản phải chờ, không lỗi. Nhiều tài khoản Copilot thì router xoay vòng như mọi provider khác.
5. Mở WebSocket (`AsyncSession.ws_connect`), gửi handshake + ping + frame chat, đọc record cho tới `type:3`. `TurnParser` cho ra `text`, `reasoning` (ChainOfThoughtSummary), ảnh sinh ra (chuyển thành Markdown `![image](url)` hoặc lưu qua `images.py` để trả về `b64_json`).
6. Lỗi 401/403 trên socket → `scope="account"`: làm mới token một lần rồi thử lại trước khi phát chữ đầu tiên; lỗi "challenge/captcha" → `scope="account"` cooldown 1 giờ với thông báo rõ; 502/timeout → `scope="target"`.
7. Usage: ước lượng `len // 4` như Gemini Web.

**Tạo ảnh:** `CopilotProvider.images()`: prompt "Generate an image: ..." qua cùng kênh chat, lấy `ImageReferenceUrls`, tải về bằng `download_image()` và lưu qua `images.py` để trả `url` + `b64_json` đúng chuẩn hiện có. Đưa vào `auto` cho ảnh sau Codex (cả hai đều thử nghiệm).

**Không hỗ trợ (ghi trong README):** tool calling, embeddings, `conversation_id` của copilot-server (UniRouter gửi cả lịch sử mỗi lượt, mỗi request là một hội thoại mới có `isStartOfSession=true`).

**Admin:** nút "Dán token" trong thẻ provider, nút "Dán token mới" ở tài khoản lỗi, hiển thị hạn access token và license. Thêm snippet kết nối client (`model = cp/copilot-auto`).

**Test:** mock WebSocket SignalR trong `tests/mock_upstream.py` (FastAPI có sẵn `@app.websocket`), phát lại fixture `imagegen_turn.json` và một lượt chat thường. Test: chat stream, deep mode có reasoning, refresh token khi 401, ảnh đầu vào, tạo ảnh, tools bị bỏ qua trong auto, xếp hàng khi hai request cùng tài khoản, dán token qua admin.

## 4. Lộ trình

### Giai đoạn 0: Nền tảng (nửa ngày)

- Thêm `.github/workflows/ci.yml`: chạy `pytest` trên Python 3.11, 3.12, 3.13; `ruff check`. Thêm `pyproject.toml` với cấu hình ruff (không đổi code style hiện tại, chỉ bắt lỗi).
- Dockerfile: user không phải root, `HEALTHCHECK` gọi `/health`, thêm `docker-compose.yml` mẫu với volume `data/`.
- Giới hạn body request (mặc định 20 MB, biến `MAX_BODY_MB`) bằng middleware đọc `Content-Length`.

### Giai đoạn 1: Tích hợp Copilot (2-3 ngày) → bản 1.6.0

Theo mục 3. Thứ tự: `copilot_protocol.py` + test parser → `copilot_auth.py` + test refresh → `copilot.py` chat stream + mock WS → ảnh vào/ra → keepalive → admin + README → `tools/copilot_login.py`.

### Giai đoạn 2: Dọn lõi (1-2 ngày) → bản 1.6.x

- Gộp vòng chọn tài khoản/fallback của `Router.open()` và `Router.call()` thành một hàm `_attempt()` dùng chung.
- Gom tải ảnh và cache upload (hiện ở `codex.py` và `gemini_web.py`) vào `unirouter/media.py`; Copilot dùng luôn.
- Dọn dict RAM: `Health.reset()` khi xóa connection, `RateLimiter` bỏ cửa sổ rỗng, `_locks` theo `weakref` hoặc dọn khi xóa connection.
- Ghi `last_used_at` theo lô mỗi phút thay vì chỉ lúc prune.
- Một session curl_cffi dùng chung cho Codex, Gemini Web, Copilot (`unirouter/http.py` quản lý cả httpx lẫn curl_cffi).

### Giai đoạn 3: Trang quản trị (2 ngày) → bản 1.7.0

- Tách `admin.html` thành `admin.html` + `admin.css` + `admin.js` (vẫn không build step, FastAPI phục vụ static).
- Tách `admin.js` theo tab: `providers.js`, `keys.js`, `combos.js`, `playground.js`, `settings.js` bằng ES module.
- Thống kê: bảng `usage_hourly` tổng hợp sẵn (request, lỗi, token theo provider/model/key theo giờ) do task nền ghi, trang Tổng quan đọc bảng này; `usage` thô giữ 7 ngày như cũ.
- Thêm biểu đồ tuổi thọ token/cookie cho cả ba provider đăng nhập (Codex, Gemini Web, Copilot) trên cùng một khung.

### Giai đoạn 4: Tính năng mới (tùy chọn, sau 1.7)

- Hạn mức theo API key theo ngày (token hoặc request), không chỉ RPM.
- Webhook/Telegram báo khi tài khoản chết (Gemini cookie hết, Copilot refresh token hỏng).
- Cache câu trả lời ngắn hạn theo hash request cho `/v1/embeddings` (vector giống nhau với cùng input).
- Export usage CSV.

## 5. Rủi ro và cách giảm

| Rủi ro | Giảm thiểu |
|---|---|
| Microsoft đổi protocol SignalR hoặc danh sách `VARIANTS` | Giữ `copilot_protocol.py` là file duy nhất chứa hằng số; ghi README cách recapture bằng DevTools; lỗi parse trả về `scope="target"` để `auto` chuyển nguồn. |
| curl_cffi `AsyncWebSocket` khác bản sync về cách báo lỗi | Có test với mock WS; dùng `recv(timeout=90)` cho idle và deadline tổng `REQUEST_TIMEOUT`. |
| Tài khoản Microsoft bị khóa vì dùng qua máy chủ | README cảnh báo như ChatGPT/Gemini; mặc định `max_concurrency=1`, gợi ý đặt RPM cho key. |
| Người dùng không có máy có màn hình để đăng nhập | Cách 2 (dán refresh token + oid) và nhập từ copilot-server cũ; hướng dẫn lấy từ DevTools (Network → `oauth2/v2.0/token`, scope `sydney`). |
| Playwright nặng | Không đưa vào requirements; `tools/copilot_login.py` tự báo cách cài khi thiếu. |

## 6. Việc cần bạn quyết

1. Thứ tự: làm Copilot trước (giai đoạn 1) rồi dọn lõi, hay dọn lõi trước? Đề xuất: giai đoạn 0 → 1 → 2, vì Copilot là giá trị thấy ngay và giai đoạn 2 gom mã sau khi đã có ba provider web thì gọn hơn.
2. Có đưa `tools/copilot_login.py` vào repo không, hay chỉ hướng dẫn chạy `python -m copilot login` từ repo gốc? Đề xuất: đưa vào, ~150 dòng, để người dùng không phải clone repo thứ hai.
3. Bản quyền: thêm dòng ghi nhận MIT của `sums001/Windows-Copilot-API` vào đầu `copilot_protocol.py` và mục "Lời cảm ơn" trong README.
