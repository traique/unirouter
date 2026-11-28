# UniRouter

Cổng AI tự host: gom ChatGPT, Gemini web, Microsoft Copilot và các nhà cung cấp model (NVIDIA NIM, Groq, OpenRouter, Gemini, Mistral, GitHub Models…) về **một địa chỉ, một API key**. Bot, Claude Code, Codex CLI hay bất kỳ app nào dùng OpenAI SDK đều gọi được, và khi một nguồn lỗi hoặc hết hạn mức thì UniRouter tự chuyển sang nguồn khác.

Viết bằng Python (FastAPI), một tiến trình, dữ liệu trong một file SQLite, hoặc Postgres (Supabase) khi host không có ổ đĩa lâu dài như Render gói free. Chạy thoải mái trên VPS nhỏ hoặc gói hosting miễn phí: khoảng 70–90 MB RAM.

```
 Bot · Claude Code · Codex CLI · Cursor · n8n · app OpenAI SDK
                         │
      Chat Completions · Responses · Anthropic Messages
      Embeddings · Tạo ảnh
                         ▼
 ┌──────────────────────── UniRouter ────────────────────────┐
 │ API key cho từng client · giới hạn model · giới hạn RPM   │
 │ model "auto" · combo: ưu tiên / xoay vòng / nhanh nhất    │
 │ nhiều key mỗi provider · tạm khóa key lỗi · tự chuyển     │
 │ nén output tool dài (RTK) · thống kê · trang quản trị     │
 └───────────────────────────────────────────────────────────┘
                         │
   ChatGPT (đăng nhập tài khoản) · Gemini web (cookie) · Microsoft Copilot (tài khoản)
   NVIDIA NIM · Groq · OpenRouter · Cerebras · Gemini · Mistral · DeepSeek
   GitHub Models · OpenCode Zen và mọi API tương thích OpenAI
```

## Tính năng

- **Dùng được ngay với model `auto`.** Thêm API key của một provider là gọi được, không cần cấu hình định tuyến. `auto` thử lần lượt mọi provider đang có key, lỗi thì chuyển tiếp.
- **Ba chuẩn API cho chat:** OpenAI Chat Completions, OpenAI Responses và Anthropic Messages, có stream, tool calling, ảnh đầu vào và suy luận (reasoning).
- **Embeddings và tạo ảnh** (`/v1/embeddings`, `/v1/images/generations`) dùng chung cơ chế chọn nguồn và tự chuyển khi lỗi. Ảnh trả về cả `url` lẫn `b64_json`.
- **ChatGPT bằng tài khoản Plus/Pro:** đăng nhập bằng mã thiết bị, dán link callback (PKCE) hoặc dán `auth.json` của Codex CLI. Token được tự làm mới, mã hóa khi lưu, và được làm mới thưa (7 ngày một lần) khi tài khoản để lâu không dùng.
- **Gemini web bằng tài khoản Google (cookie):** chat có stream với Flash, Pro, Thinking qua gemini.google.com, có tìm kiếm web sẵn. Cookie được tự xoay khoảng 10 phút một lần (kể cả khi tài khoản đang tạm tắt) và lưu lại để giữ phiên; token trang được cache một giờ nên mỗi request chỉ là một lần gọi; request bị từ chối thì tự xoay cookie, tải lại token và gửi lại một lần. Nhận ảnh đầu vào (data: base64 hoặc URL công khai, tối đa 10 ảnh, mỗi ảnh 20MB): ảnh được upload lên Gemini rồi đính kèm vào câu hỏi; ảnh nào không đọc hoặc upload được thì request tự chuyển sang nguồn khác. Không hỗ trợ tool calling: request có tools tự chuyển sang nguồn khác.
- **Microsoft Copilot bằng tài khoản Microsoft:** chat có stream qua copilot.com với ba chế độ nhanh / tự động / suy luận sâu (có tóm tắt suy nghĩ), tìm kiếm web sẵn, nhận ảnh đầu vào (tối đa 4 ảnh) và tạo ảnh. Đăng nhập một lần trên máy bạn bằng `tools/copilot_login.py` rồi dán token; UniRouter tự làm mới token bằng refresh token (~8 giờ một lần), mã hóa khi lưu. Mỗi tài khoản chạy một lượt một lúc, request đến sau xếp hàng. Không hỗ trợ tool calling: request có tools tự chuyển sang nguồn khác.
- **Combo (alias):** đặt một tên model ảo (vd `gpt-4o`) trỏ tới nhiều model thật, với bốn chiến lược: ưu tiên, xoay vòng, nhanh nhất, ngẫu nhiên.
- **Chịu lỗi tốt:** nhiều key cho mỗi provider, tạm khóa key bị 429/hết hạn mức đến lúc reset, circuit breaker cho nguồn lỗi liên tiếp, chỉ đổi nguồn khi chưa gửi chữ nào cho client.
- **Bảo mật:** API key riêng cho từng bot (giới hạn model, chọn nguồn trả lời và thứ tự ưu tiên, giới hạn request/phút), token và key provider mã hóa bằng `SECRET_KEY`, trang quản trị chống dò mật khẩu và CSRF.
- **Trang quản trị** sáng/tối, dùng tốt trên điện thoại: bảng tín hiệu cho biết tài khoản nào khỏe hay lỗi kèm nút sửa ngay tại chỗ; tình trạng token/cookie của từng tài khoản đăng nhập (ChatGPT, Gemini web, Copilot); thống kê lưu lượng, lỗi, token theo model và theo key (24 giờ và 7 ngày đọc từ bảng tổng hợp theo giờ, giữ 90 ngày); quản lý nguồn, combo, key; khu thử nghiệm chat, tạo ảnh, embedding; sao lưu dữ liệu một chạm.
- **RTK Token Saver:** nén output tool dài (git diff, grep, log lặp) trước khi gửi lên model, giảm token cho các agent lập trình.

## Cài đặt nhanh

Cần Python 3.11 trở lên.

```bash
git clone https://github.com/traique/unirouter && cd unirouter
pip install -r requirements.txt
cp .env.example .env        # đặt ADMIN_PASSWORD và SECRET_KEY
python main.py              # mở http://localhost:20128/admin
```

App tự đọc file `.env` trong thư mục chạy. Tạo `SECRET_KEY` bằng:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Hoặc dùng Docker (image chạy bằng user thường, có healthcheck):

```bash
docker build -t unirouter .
docker run -d -p 20128:20128 -v $PWD/data:/app/data \
  -e ADMIN_PASSWORD=... -e SECRET_KEY=... unirouter
# hoặc: đặt ADMIN_PASSWORD, SECRET_KEY trong .env rồi
docker compose up -d
```

### Biến môi trường

| Biến | Ý nghĩa |
|---|---|
| `ADMIN_PASSWORD` | Mật khẩu trang `/admin`. Bỏ trống thì trang quản trị bị tắt. |
| `SECRET_KEY` | Khóa mã hóa token/API key trong SQLite và ký cookie. **Không đổi sau khi đã thêm tài khoản.** Bỏ trống thì app tự sinh và lưu ở `data/secret.key`. |
| `ADMIN_USERNAME` | Tên đăng nhập, mặc định `admin`. |
| `MASTER_API_KEY` | Tùy chọn: một key gọi được mọi model. Key cho từng bot nên tạo trong `/admin`. |
| `PORT` / `SERVER_PORT` | Cổng lắng nghe, mặc định `20128`. |
| `PUBLIC_URL` | Địa chỉ public (vd `https://ai.example.com`) dùng khi tạo link ảnh. Bỏ trống thì lấy từ request. |
| `DATA_DIR` | Thư mục dữ liệu, mặc định `./data`. |
| `COOKIE_SECURE` | `auto` / `true` / `false`: cookie admin chỉ gửi qua HTTPS. |
| `REQUEST_TIMEOUT` | Thời gian chờ upstream tối đa (giây), mặc định 300. |
| `GEMINI_WEB_PROXY` | Tùy chọn: proxy riêng cho Gemini web (vd `http://user:pass@host:port`), dùng khi IP máy chủ bị Google bắt xác minh. |
| `COPILOT_PROXY` | Tùy chọn: proxy riêng cho Microsoft Copilot (copilot.com, substrate.office.com, login.microsoftonline.com). |
| `MAX_BODY_MB` | Kích thước body request tối đa, mặc định 30 MB (đủ cho ảnh 20 MB dạng base64). |
| `DATABASE_URL` | Tùy chọn: lưu dữ liệu ở Postgres thay cho SQLite, vd Supabase Session pooler. Đặt biến này thì bắt buộc đặt `SECRET_KEY`. |
| `DATABASE_SCHEMA` | Schema Postgres chứa bảng của UniRouter, mặc định `unirouter`. |

## Triển khai trên hosting kiểu panel (Botkeep, Pterodactyl…)

1. Tạo server Python, 1 slot, khoảng 256 MB RAM là đủ.
2. Đưa code lên bằng GitHub hoặc file ZIP (giải nén sao cho `main.py` và `requirements.txt` nằm ở thư mục gốc).
3. Lệnh khởi động: `python main.py`. Nếu panel có ô "requirements file", điền `requirements.txt`.
4. Thêm biến `ADMIN_PASSWORD` và `SECRET_KEY` trong mục biến môi trường của panel. Panel ghi biến vào `.env` hay truyền thẳng vào tiến trình đều được.
5. App tự dùng cổng panel cấp qua `SERVER_PORT`. Kiểm tra bằng `http://<địa-chỉ>:<cổng>/health`, rồi mở `/admin`.
6. Nên gắn domain có HTTPS nếu panel hỗ trợ, và đặt `PUBLIC_URL` theo domain đó.

## Triển khai trên Render + Supabase

Render gói free xóa ổ đĩa mỗi lần khởi động lại hoặc deploy, nên bản chạy trên Render lưu dữ liệu ở Postgres của Supabase. Bản này độc lập với bản trên Botkeep: hai bản có dữ liệu riêng, Botkeep vẫn dùng SQLite như cũ.

**1. Supabase**

1. Tạo project mới, chọn region gần Render, ví dụ Southeast Asia (Singapore). Ghi lại mật khẩu database.
2. Bấm **Connect**, chọn **Session pooler** (cổng 5432) và copy chuỗi kết nối, dạng `postgresql://postgres.<project-ref>:[YOUR-PASSWORD]@aws-0-<region>.pooler.supabase.com:5432/postgres`. Thay `[YOUR-PASSWORD]` bằng mật khẩu; mật khẩu có ký tự đặc biệt như `@ # / ?` thì phải mã hóa URL (vd `@` thành `%40`).
3. Không dùng *Direct connection* (gói free chỉ có IPv6, Render không kết nối được) và không dùng *Transaction pooler* cổng 6543 (UniRouter sẽ báo lỗi).

UniRouter tự tạo bảng trong schema riêng `unirouter`, không đụng tới bảng khác của project và không lộ qua Data API của Supabase.

**2. Render**

1. **New → Blueprint**, chọn repo này: Render đọc `render.yaml` và tạo web service gói free ở Singapore. Hoặc tạo **Web Service** bằng tay với Build Command `pip install -r requirements-render.txt`, Start Command `python main.py`, Health Check Path `/health`.
2. Nhập biến môi trường: `ADMIN_PASSWORD`, `SECRET_KEY` (tạo bằng lệnh ở phần Cài đặt nhanh, **không đổi về sau**), `DATABASE_URL` (chuỗi ở bước trên). `PUBLIC_URL` tự lấy địa chỉ `*.onrender.com`, chỉ đặt khi dùng domain riêng.
3. Deploy xong, mở `https://<tên>.onrender.com/health`: phải thấy `"storage": "postgres"`. Thanh bên của trang quản trị cũng ghi *Phiên bản … · Postgres*.

**3. Giữ Render không ngủ**

Render free ngủ sau 15 phút không có request và mất khoảng một phút để thức dậy. Tạo monitor HTTP(s) trên UptimeRobot trỏ tới `https://<tên>.onrender.com/health`, chu kỳ 5 phút. `/health` kiểm tra kết nối Supabase mỗi phút một lần và trả 503 khi không truy cập được, nên UptimeRobot cũng báo khi Supabase có sự cố. Lượt gọi này cũng giữ project Supabase hoạt động (gói free tạm dừng project sau một tuần ít hoạt động).

Một service chạy 24/7 dùng khoảng 744 trong 750 giờ free mỗi tháng của workspace Render, nên chỉ giữ thức được một service free.

**Lưu ý khi chạy hai bản độc lập**

- **Không dùng chung tài khoản ChatGPT, Gemini web hay Copilot giữa Botkeep và Render.** Token và cookie của chúng tự xoay; hai bản cùng làm mới một tài khoản sẽ làm hỏng phiên, OpenAI có thể thu hồi cả phiên ChatGPT. API key của NVIDIA, Groq, OpenRouter… thì dùng chung được.
- Ảnh tạo ra trên Render nằm trên đĩa tạm: link ảnh mất khi Render khởi động lại, `b64_json` thì vẫn có.
- Muốn mang nguồn, combo và API key từ Botkeep sang Render: tải bản sao ở Botkeep, rồi chạy trên máy bạn (cần `pip install -r requirements-render.txt`):

  ```bash
  python -m unirouter.dbcopy unirouter-botkeep.db "postgresql://...supabase.com:5432/postgres" --skip-logins
  ```

  `--skip-logins` bỏ tài khoản ChatGPT/Gemini/Copilot. Bản Render khi đó phải đặt **cùng `SECRET_KEY`** với Botkeep để đọc được API key đã mã hóa.

## Bắt đầu trong trang quản trị

1. **Nguồn AI:** chọn một nguồn trong mục *Thêm nguồn*, bấm **Lấy key** để đăng ký (đa số miễn phí), dán key vào. Với mọi provider, app tự lấy danh sách model từ chính provider và gọi thử: provider có đánh dấu model miễn phí (đuôi `:free`/`-free` hoặc giá 0, như OpenRouter, OpenCode Zen) thì chỉ thêm các model đó; provider không đánh dấu (Groq, Gemini, NVIDIA, DeepSeek, GitHub Models, provider tùy chỉnh…) thì thêm tất cả. Bấm **Lấy model** trong thẻ nguồn để lấy lại bất cứ lúc nào (với ChatGPT là danh sách model tài khoản được dùng); nếu còn model trả phí chưa thêm, app sẽ hỏi. Có thể dán nhiều key, mỗi dòng một key, để xoay vòng.
2. **ChatGPT:** bấm **Đăng nhập ChatGPT** và chọn một trong ba cách: **Mã thiết bị** (mở link, nhập mã), **Dán callback** (đăng nhập, rồi dán địa chỉ `localhost:1455/...` mà trình duyệt chuyển tới), hoặc **auth.json** (chạy `codex login` trên máy bạn rồi dán `~/.codex/auth.json`).
3. **Gemini web:** bấm **Dán cookie** ở nguồn *Gemini Web (cookie)*. Đăng nhập gemini.google.com trong cửa sổ ẩn danh, xuất cookie (cần tối thiểu `__Secure-1PSID` và `__Secure-1PSIDTS`), dán vào rồi đóng cửa sổ, **không bấm Đăng xuất**. Gọi bằng `gmw/gemini-flash`, `gmw/gemini-pro`, `gmw/gemini-thinking`, `gmw/gemini-auto` hoặc `gmw/gemini-flash-lite`.
4. **Microsoft Copilot:** bấm **Dán token** ở nguồn *Microsoft Copilot (tài khoản)*. Trên máy có trình duyệt, chạy `pip install playwright && playwright install chromium`, rồi `python tools/copilot_login.py`: một cửa sổ copilot.com mở ra, đăng nhập Microsoft hoặc Google, script tự đóng và in ra `token.json`. Dán JSON đó vào. Cũng nhận `session/token.json` của [copilot-server](https://github.com/1823616178/copilot-server) hoặc chỉ refresh token. Gọi bằng `cp/copilot-auto`, `cp/copilot-quick`, `cp/copilot-deep` (hậu tố `-low`/`-high` như ChatGPT cũng được).
5. **API key:** tạo một key `sk-uni-…` cho mỗi bot hoặc công cụ. Ở mục **Nguồn trả lời** có thể chọn một nguồn để key luôn trả lời bằng nguồn đó, hoặc chọn nhiều nguồn và xếp thứ tự ưu tiên bằng ↑ ↓: *Chỉ dùng các nguồn đã chọn* (gọi model của nguồn khác bị từ chối 403) hoặc *Ưu tiên các nguồn đã chọn* (lỗi thì vẫn chuyển sang nguồn khác).
6. Gọi model `auto`. Phần **Cài đặt → Kết nối client** có sẵn cấu hình mẫu để copy.

Bấm vào một chip model trong thẻ provider để chọn nhanh: đặt làm model cho `auto`, gọi thử, copy tên hoặc bỏ khỏi danh sách. Chip có nhãn `auto` là model provider đó đang dùng khi gọi `auto`. Mọi provider đều có nút **+ model** để gõ tay tên model (cách nhau bằng dấu phẩy) khi app không tự lấy được, kể cả provider chưa có key; provider đã có key còn có **Lấy model** để lấy lại danh sách từ provider bất cứ lúc nào.

Provider không có trong danh sách: bấm **Nguồn tùy chỉnh**, nhập tên, Base URL, API key. Header và các tùy chọn tương thích được tự xử lý.

## Gọi API

```bash
curl https://ai.example.com/v1/chat/completions \
  -H "Authorization: Bearer sk-uni-..." -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Xin chào"}],"stream":true}'
```

| Client | Cấu hình |
|---|---|
| OpenAI SDK, bot, n8n, Dify | `base_url = https://ai.example.com/v1`, `api_key = sk-uni-…`, `model = auto` |
| Claude Code | `ANTHROPIC_BASE_URL=https://ai.example.com`, `ANTHROPIC_AUTH_TOKEN=sk-uni-…`, `ANTHROPIC_MODEL=auto` |
| Codex CLI | trong `~/.codex/config.toml`: provider với `base_url = "https://ai.example.com/v1"`, `wire_api = "responses"` |
| Anthropic SDK | `base_url = "https://ai.example.com"`, `api_key = "sk-uni-…"` |

### Tên model

| Cách gọi | Ví dụ | Nghĩa |
|---|---|---|
| `auto` | `auto` | Mọi provider đang có key, thử lần lượt |
| `tiền_tố/model` | `cx/gpt-5.6-sol`, `groq/openai/gpt-oss-120b` | Đúng model đó của đúng provider |
| tên combo | `gpt-4o`, `fast` | Danh sách model bạn tự định nghĩa |
| tên model trần | `deepseek-chat` | Provider nào có model đó |

Với ChatGPT, thêm hậu tố `-low`, `-medium`, `-high`, `-xhigh` để chọn mức suy luận, ví dụ `cx/gpt-5.6-sol-high`. Với Copilot, `cp/copilot-quick` / `cp/copilot-auto` / `cp/copilot-deep` là ba chế độ trả lời; `cp/copilot-auto` còn nhận `reasoning_effort` trong body (`none`/`minimal` → nhanh, `high` → suy luận sâu). Client gửi tên model không tồn tại (vd `gpt-4o`, `claude-…`) sẽ tự chạy qua model mặc định, trừ khi bạn tắt trong Cài đặt.

### Embeddings

```bash
curl https://ai.example.com/v1/embeddings -H "Authorization: Bearer sk-uni-..." \
  -H "Content-Type: application/json" -d '{"model":"auto","input":["Xin chào","Tạm biệt"]}'
```

`auto` dùng các provider có model embedding: NVIDIA NIM, Gemini, Mistral và GitHub Models có sẵn model mặc định. Đổi model ở **Nguồn AI → Sửa → Nâng cao → Model embedding**. Lưu ý: vector từ các model khác nhau không so sánh được với nhau, nên với cơ sở dữ liệu vector hãy gọi một model cố định (vd `gm/gemini-embedding-001`) thay vì `auto`.

### Tạo ảnh

```bash
curl https://ai.example.com/v1/images/generations -H "Authorization: Bearer sk-uni-..." \
  -H "Content-Type: application/json" -d '{"model":"auto","prompt":"một chú mèo cam","size":"1024x1024"}'
```

- Provider có endpoint `/images/generations` tương thích OpenAI: đặt **Model tạo ảnh** khi sửa provider, hoặc app tự nhận diện từ tên model (flux, imagen, gpt-image…).
- ChatGPT (thử nghiệm): tạo ảnh bằng công cụ tạo ảnh của tài khoản ChatGPT, gọi qua `cx/gpt-image` hoặc để `auto` dùng khi không còn nguồn nào khác.
- Microsoft Copilot (thử nghiệm): hỏi Copilot vẽ rồi tải ảnh về, gọi qua `cp/copilot-auto`.
- Kết quả có `data[].url` (link tạm, tự xóa sau 24 giờ) và `data[].b64_json`. Gửi `"response_format":"b64_json"` nếu chỉ cần base64.

### Endpoint

| Endpoint | Mô tả |
|---|---|
| `POST /v1/chat/completions` | OpenAI Chat Completions |
| `POST /v1/responses` | OpenAI Responses (chuyển thẳng tới ChatGPT, tự chuyển đổi với provider khác) |
| `POST /v1/messages`, `/v1/messages/count_tokens` | Anthropic Messages |
| `POST /v1/embeddings` | Embeddings |
| `POST /v1/images/generations` | Tạo ảnh |
| `GET /admin/api/*` | API trang quản trị (cần đăng nhập) |
| `GET /v1/models` | Danh sách model, combo và `auto` |
| `GET /health` | Kiểm tra trạng thái |

## Khi có lỗi

| Lỗi từ provider | UniRouter xử lý |
|---|---|
| 429, 401, 403, hết hạn mức | Tạm khóa key đó (theo Retry-After hoặc thời điểm reset), thử key khác cùng provider, rồi tới nguồn kế tiếp |
| 5xx, timeout, lỗi mạng | Thử nguồn kế tiếp. Lỗi liên tiếp vượt ngưỡng thì nguồn đó nghỉ một lúc |
| Model không tồn tại, vượt context | Thử nguồn kế tiếp |
| ChatGPT báo model không còn hỗ trợ (`model is not supported`) | Bỏ model đó khỏi danh sách của provider; `auto` thử ngay model ChatGPT kế tiếp |
| Request sai tham số | Trả lỗi ngay cho client |
| Lỗi giữa lúc đang stream | Báo lỗi trong stream, không ghép câu trả lời từ hai model |

Khi model suy nghĩ lâu, UniRouter gửi `: keepalive` mỗi 15 giây để proxy không cắt kết nối.

## Sao lưu và khôi phục

Toàn bộ dữ liệu nằm trong `data/unirouter.db` (cộng `data/secret.key` nếu không đặt `SECRET_KEY`), hoặc trong Postgres khi đặt `DATABASE_URL`. Nhật ký request thô giữ theo *Giữ nhật ký (ngày)*; thống kê tổng hợp theo giờ (bảng `usage_hourly`) giữ theo *Giữ thống kê theo giờ*, mặc định 90 ngày.

- **Sao lưu:** bấm **Tải bản sao dữ liệu** trong **Cài đặt**. File tải về luôn là SQLite, kể cả khi app chạy Postgres.
- **Khôi phục vào SQLite:** dừng app, chép file vào `data/unirouter.db`, chạy lại với **cùng `SECRET_KEY`**.
- **Khôi phục vào Postgres:** chạy `python -m unirouter.dbcopy ban-sao.db "postgresql://..."` (thêm `--yes` nếu đích đã có dữ liệu), rồi khởi động lại app với **cùng `SECRET_KEY`**.

## Lưu ý về ChatGPT

Provider ChatGPT dùng endpoint nội bộ mà Codex CLI dùng, **không phải API chính thức**:

- Có thể ngừng chạy khi OpenAI thay đổi backend. Khi đó cập nhật `CODEX_VERSION` trong `unirouter/providers/codex_auth.py`.
- Dùng tài khoản qua máy chủ trung gian, chia sẻ cho nhiều người hoặc gọi với tần suất cao có thể vi phạm điều khoản và khiến tài khoản bị khóa.
- Nên luôn có thêm ít nhất một provider dùng API key thật để `auto` có chỗ chuyển sang.

## Lưu ý về Microsoft Copilot

Provider Copilot dùng giao thức nội bộ của copilot.com (WebSocket SignalR tới `substrate.office.com`), **không phải API chính thức**:

- Có thể hỏng khi Microsoft đổi giao thức. Mọi hằng số nằm trong `unirouter/providers/copilot_protocol.py`; bắt lại bằng DevTools → Network → WS trên copilot.com.
- Đăng nhập lần đầu phải qua trình duyệt trên máy bạn (`tools/copilot_login.py`, cần Playwright; không cần trên máy chủ). Sau đó token tự làm mới bằng HTTP. Refresh token hết hạn hoặc bị thu hồi thì trang quản trị báo đỏ và có nút **Dán token mới**.
- Một tài khoản không chịu được request song song: UniRouter chạy từng lượt một cho mỗi tài khoản (chỉnh *Số lượt đồng thời* khi sửa provider). Khoảng 12-15 request/phút là bắt đầu bị Copilot trả 502; nên đặt giới hạn request/phút cho API key. Tài khoản miễn phí có hạn mức theo ngày.
- Copilot yêu cầu xác minh người (captcha) thì tài khoản bị tạm khóa 1 giờ: mở copilot.com trong trình duyệt đã đăng nhập, vượt kiểm tra rồi bấm **Mở khóa**.
- Không hỗ trợ tool calling và embeddings. Tài khoản Copilot Pro / Microsoft 365: để *Loại tài khoản* là Premium; tài khoản thường chọn Free.
- Dùng tài khoản qua máy chủ trung gian có thể vi phạm điều khoản của Microsoft. Nên dùng tài khoản phụ.

Phần giao thức và cách đăng nhập chuyển thể từ [Windows-Copilot-API](https://github.com/sums001/Windows-Copilot-API) (MIT) qua bản fork [copilot-server](https://github.com/1823616178/copilot-server).

## Lưu ý về Gemini web

Provider Gemini Web dùng endpoint nội bộ của gemini.google.com, **không phải API chính thức**:

- Có thể hỏng khi Google đổi giao diện web. Không có refresh token như ChatGPT, nên dù UniRouter tự xoay cookie, thỉnh thoảng vẫn phải dán cookie mới. Trang quản trị báo đỏ và có nút **Dán cookie mới** ngay trên tài khoản bị lỗi.
- Cookie là chìa khóa của **cả tài khoản Google**, không riêng Gemini. Nên dùng tài khoản phụ.
- Mặc định bật *chat tạm* để hội thoại không lưu vào lịch sử Google. Tắt trong **Sửa → Nâng cao** nếu muốn.
- Tài khoản miễn phí vẫn có hạn mức theo ngày cho Pro và chế độ thinking; khi chạm hạn mức, `auto` và combo tự chuyển nguồn.
- Không hỗ trợ tool calling, tạo ảnh và embeddings qua nguồn này.
- Nhiều tài khoản Gemini dùng được cùng lúc: cookie của từng tài khoản được gửi riêng, không lẫn sang nhau.
- Khi xoay cookie, UniRouter chỉ nhận các cookie phiên (`*PSIDTS`, `*PSIDCC`, `SIDCC`) và bỏ qua cookie Google gửi để xóa. Nếu phiên vẫn bị đăng xuất, UniRouter thử lại bộ cookie chạy tốt gần nhất trước khi báo lỗi. Phiên đã lỗi thì ngừng xoay, chỉ kiểm tra lại mỗi giờ.
- **Đo tuổi thọ cookie:** mỗi lần dán cookie, UniRouter ghi lúc dán, lần cuối cookie còn chạy và lúc phát hiện chết (sai lệch khoảng 10 phút: khi Google từ chối xoay cookie, UniRouter kiểm tra phiên ngay). Mỗi tài khoản có nút **Lịch sử cookie** với tuổi thọ trung bình, ngắn nhất, dài nhất của 20 cookie gần nhất, kể cả khi bạn để `auto` chuyển sang nguồn khác và lâu không vào xem.
- Thông báo lỗi phân biệt: Google đăng xuất phiên (cần dán cookie mới), Google bắt xác minh vì IP (đặt `GEMINI_WEB_PROXY`), và trang Gemini đổi giao diện (cần cập nhật UniRouter).

## Phát triển

```bash
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
python -m pytest tests -q
```

Bộ test chạy với upstream giả lập (kể cả WebSocket hub giả của Copilot) và SDK `openai`/`anthropic` thật. CI trên GitHub Actions chạy ruff và test với Python 3.11, 3.12, 3.13.

Chạy lại toàn bộ test trên Postgres (cần một database trống để test):

```bash
TEST_DATABASE_URL=postgresql://postgres:pw@127.0.0.1:5432/unirouter_test python -m pytest tests -q
```

```
unirouter/
  api.py           endpoint /v1
  router.py        chọn nguồn, combo, tự chuyển khi lỗi
  health.py        tạm khóa key, circuit breaker, giới hạn request
  providers/       ChatGPT (Codex), Gemini Web, Microsoft Copilot, API tương thích OpenAI, danh mục provider
  media.py         giải mã / tải ảnh đầu vào (chống SSRF), cache upload
  formats/         chuyển đổi Chat ↔ Responses ↔ Anthropic
  rtk.py           nén output tool
  images.py        lưu tạm ảnh đã tạo
  db.py            lưu trữ + cache RAM; dbbackend.py: SQLite hoặc Postgres; dbcopy.py: chép dữ liệu giữa hai loại
  admin.py         API trang quản trị
  static/admin.html, static/admin/*.js, admin.css   trang quản trị, JS tách theo tab (không cần build)
```
