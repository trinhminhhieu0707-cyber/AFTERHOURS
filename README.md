# AFTERHOURS — Bưu Điện Đêm (Anonymous 18+ Midnight Sanctuary)

> **Full-stack Privacy-First Web App & Mobile PWA** — FastAPI · PostgreSQL 16 (`pgvector` + raw SQL `psycopg` 3) · Next.js 15 App Router · OpenAPI Type Codegen · Fail-Safe AI Safety & Semantic Similarity · Zero Third-Party Trackers.

**AFTERHOURS** là không gian ẩn danh dành cho người dùng **18+** theo định vị **Bưu Điện Đêm**:
- **Nhịp Đêm khóa mềm (`22:00–05:00` VN) & Vé Đêm PNG:** ban ngày bật khóa mềm (vẫn cho đăng ký, đọc thư cũ, đặt sẵn thư chờ ca đêm); màn hình **Đêm nay** hiển thị những ô cửa sổ còn sáng đèn ẩn danh + nút gửi tia ấm, và xuất ảnh **Vé Đêm Story 9:16 PNG** hoàn toàn cục bộ bằng HTML5 Canvas (0 PII, 0 nội dung riêng tư).
- **Bưu Điện Thư Thất Lạc:** thả đi lá thư bạn không bao giờ dám gửi ngoài đời thật (8 nhãn người nhận tượng trưng) và cho phép người lạ tại **Biển Đêm** nhận đọc/hồi âm hộ (tối đa `3` lá/đêm, bảo vệ chống cào dữ liệu bằng Quy tắc 3).
- **3 Cánh Cửa Trong Bóng Tối:** ghép cặp bất đồng bộ chống race condition (`FOR UPDATE SKIP LOCKED`), đi qua 3 vòng câu hỏi sâu dần với cơ chế **Đồng mở khóa** (backend ẩn tuyệt đối câu trả lời của đối phương tới khi cả 2 cùng nộp) và **lọc luật cứng tức thì**; kết thúc có thể đồng thuận chuyển thẳng sang chuỗi thư chậm.
- **Truyện song song, Âm thanh nền cục bộ & Thư gửi tương lai:** tìm tối đa 3 câu chuyện tương đồng (`pgvector`), 3 sắc thái đồng cảm không số đếm like, nhịp thư linh hoạt (`60–120` phút thư `#1` → `5–15` phút khi mở chuỗi, đồng thuận `+6` thư tối đa `18`), âm thanh mưa/lửa tổng hợp bằng **Web Audio API**, và **Time Capsule (`7 / 30 / 90` ngày)**.

---

## Kiến trúc hệ thống (System Architecture)

```mermaid
flowchart LR
    U["Trình duyệt / Mobile PWA<br/>(Web Audio + Canvas PNG)"] -->|SameSite=Lax Cookie + CSRF| FE["Next.js 15 App Router<br/>(/api/* Proxy + OpenAPI Types)"]
    FE -->|HTTP/JSON| API["FastAPI Backend<br/>(72 Endpoints + PolicyService)"]
    API -->|Raw Parameterized SQL| PG[("PostgreSQL 16 + pgvector<br/>Triggers · Views · SKIP LOCKED")]
    PG <-->|Poll jobs / Deliver / Expire / Purge| WK["Background Worker<br/>(No Redis Required)"]
    API -->|Fail-Safe 3-Layer Safety| AI["Safety Agent (scan_rules + LLM)<br/>& Embedding Provider"]
    WK --> AI
```

## Điểm nhấn kỹ thuật & Các đánh đổi thiết kế (Engineering Highlights & Trade-offs)

| Hạng mục | Giải pháp đã triển khai | Đánh đổi / Lý do chọn |
| --- | --- | --- |
| **Concurrency không cần Redis** | Hàng đợi `jobs`, giao thư `deliver_due_letters` và ghép cặp *3 Cánh Cửa* dùng PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED`. | Giảm mạnh chi phí hạ tầng & điểm lỗi cho MVP/Closed Beta nhưng vẫn đảm bảo an toàn đa worker (đã kiểm chứng bằng test 2 worker song song). |
| **Authorization & Anti-IDOR** | Tập trung 100% kiểm quyền tại [policy.py](backend/app/core/policy.py); mọi tài nguyên của người khác không thuộc Quy tắc 3 đều trả `404 NOT_FOUND` (không lộ tồn tại). | Tránh lặp logic phân quyền rải rác ở router; view `v_public_posts` tách PII ngay từ tầng DB. |
| **Security & Privacy-by-Design** | `HttpOnly` + `SameSite=Lax` cookie qua Next.js `/api/*` proxy, CSRF token gắn phiên, Argon2id, TOTP MFA mã hóa **AES-256-GCM** (step-up 15 phút cho Admin), 0 `localStorage` cho bản nháp, 0 font/script bên thứ ba. | Giữ cookie an toàn cùng site mà không cần cấu hình CORS phức tạp; kiểm soát tự động bằng bộ static privacy test trong Vitest. |
| **Fail-Safe AI & Closed Beta** | Safety Agent 3 lớp (`scan_rules` → LLM → Policy floor) luôn fail-safe về `in_review` khi lỗi/timeout 5s; hỗ trợ `SAFETY_MODE=manual_review` + CLI duyệt tay & `INVITE_ONLY=true`; riêng *3 Cánh Cửa* dùng lọc luật cứng tức thì. | Vận hành an toàn ngay cả khi chưa bật LLM ở closed beta mà vẫn giữ được nhịp hồi hộp tức thì của *3 Cánh Cửa*. |
| **Contract-First Full-Stack** | Sinh `frontend/src/lib/api-types.ts` tự động từ `/openapi.json` (`openapi-typescript`) + CI kiểm tra OpenAPI drift tự động ([ci.yml](.github/workflows/ci.yml)). | Ngăn lệch schema giữa backend Python và frontend TypeScript ngay tại bước PR/CI. |

## Kiểm thử & Hồ sơ QA (Test Pyramid & QA Artifacts)
Dự án áp dụng đầy đủ chiến lược **Test Pyramid** kèm bộ tài liệu kiểm thử chuẩn thực tế phục vụ cả vận hành lẫn đánh giá QA:
- **Tài liệu & Quy trình QA ([docs/qa/](docs/qa/)):**
  - [Master Test Plan](docs/qa/test_plan.md) — phạm vi, chiến lược đa tầng, Entry/Exit Criteria, Risk Register.
  - [72 Test Cases Matrix](docs/qa/test_cases.md) & bản Excel UTF-8 BOM ([test_cases.csv](docs/qa/test_cases.csv)) — đủ Positive, Negative, Boundary, Security/IDOR, Concurrency, State Transition và Mobile PWA.
  - [Requirement Traceability Matrix (RTM)](docs/qa/rtm.md) — truy vết `100%` (`14/14` nhóm yêu cầu → Test Case → Automated Test).
  - [Sample Bug Reports](docs/qa/bug_reports.md) — `6` lỗi thực tế phát hiện và xác minh sửa lỗi trong quá trình phát triển.
  - [Postman API Collection v2.1](docs/qa/afterhours.postman_collection.json) & [Environment](docs/qa/afterhours.postman_environment.json) — `17` request kèm `pm.test(...)` scripts tự động bắt `X-CSRF-Token` và kiểm tra Security/Privacy.
- **Backend (`pytest` trên PostgreSQL 16 + `pgvector` thật):** **`112` tests** (auth, MFA, CSRF, rate limit, idempotency, safety agent, similarity, concurrent workers, 30-day anonymization/purge, closed beta invites/manual review, flagship Night Post Office, `/ready` DB readiness, `DEMO_MODE` guards).
- **Frontend Unit & Static Privacy (`Vitest` + `tsc` + `next build`):** **`11` tests** + `0` lỗi TypeScript + `21` route build sạch.
- **Browser E2E Automation (`Playwright` theo Page Object Model tại [frontend/e2e/](frontend/e2e/)):** **`6` E2E tests** chạy trên Chromium thật (Desktop + **Mobile viewport `390×844`**), kiểm chứng đăng nhập/bảo vệ route, **2 trình duyệt song song mở khóa đồng thời *3 Cánh Cửa***, zero `localStorage` & zero third-party network requests, PWA manifest, và tải file ảnh **Vé Đêm PNG** thật.
  ```powershell
  cd frontend
  npm.cmd run test:e2e
  npm.cmd run test:e2e:report
  ```
- **Health & Readiness Probes:** `GET /health` (liveness) và `GET /ready` (kiểm tra kết nối PostgreSQL thực tế, trả `503` nếu DB không khả dụng).

---

## Triển khai Live Demo nhanh cho Portfolio (Vercel + Render / Railway / VPS)
Để người xem Portfolio có thể bấm dùng thử **ngay lập tức** mà không cần xin mã mời:
1. **Backend & Worker (Render / Railway / Fly.io / VPS):** deploy từ [Dockerfile](Dockerfile) gắn PostgreSQL `pgvector:pg16`, chạy `python -m app.db.migrate`, bật bộ biến môi trường staging/demo:
   - `APP_ENV=staging`, `DEMO_MODE=true`, `SAFETY_DEV_STUB=true`, `SAFETY_MODE=auto`, `EMBEDDING_PROVIDER=hashing`, `EMAIL_PROVIDER=noop`, `COOKIE_SECURE=true` (trên HTTPS).
   - *(Bảo vệ cứng: `DEMO_MODE=true` và `SAFETY_DEV_STUB=true` sẽ **từ chối khởi động** nếu `APP_ENV=production`.)*
2. **Frontend & Mobile PWA (Vercel):** trỏ Root Directory vào `frontend/`, đặt `API_INTERNAL_URL=https://<backend-domain>`. Nút **«✦ Trải nghiệm nhanh (Tài khoản Demo)»** sẽ tự hiện trên trang chủ và trang đăng nhập (tự tạo tài khoản demo + cửa sổ sáng đèn + thư thất lạc + 1 cánh cửa *Mất ngủ* đang chờ ghép).
3. **Cài đặt như ứng dụng di động (PWA):** mở URL trên Safari (iOS) → *Chia sẻ → Thêm vào Màn hình chính*, hoặc Chrome (Android) → *Cài đặt ứng dụng*.

---

## Yêu cầu môi trường (Phát triển Local)
- Python 3.12+
- PostgreSQL 15+ với extension `citext` và `vector` (`pgvector`) — có sẵn qua [docker-compose.yml](docker-compose.yml).

## Khởi chạy nhanh (Dev)
1. Khởi động PostgreSQL + `pgvector`:
   ```powershell
   docker compose up -d
   ```
   *(Hoặc chạy trọn bộ Postgres + API + Worker trong Docker: `docker compose --profile full up --build`)*
2. Cài dependencies:
   ```powershell
   pip install -r backend/requirements.txt
   ```
3. Sao chép `.env.example` sang `.env` và điền biến môi trường phù hợp.
4. Chạy migration SQL tuần tự (`001_init.sql` → `006_flagship_night_post_office.sql`):
   ```powershell
   $env:PYTHONPATH = "backend"
   python -m app.db.migrate
   ```
5. (Chỉ môi trường dev) Seed tài khoản mẫu và 40 câu chuyện **tổng hợp** để thử API trên Swagger UI (`/docs`):
   ```powershell
   $env:PYTHONPATH = "backend"
   python -m app.scripts.seed_dev
   python -m app.scripts.seed_stories
   ```
6. Chạy API server và Worker nền (mở 2 terminal PowerShell riêng):
   ```powershell
   # Terminal 1 — API server (dùng SAFETY_DEV_STUB=true khi dev chưa có API key Safety LLM):
   $env:PYTHONPATH = "backend"
   $env:SAFETY_DEV_STUB = "true"
   $env:EMBEDDING_PROVIDER = "hashing"
   uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

   # Terminal 2 — Worker nền (safety_check, embed_post, giao thư mỗi phút, hết hạn thread, dọn dữ liệu, ẩn danh hóa tài khoản):
   $env:PYTHONPATH = "backend"
   $env:SAFETY_DEV_STUB = "true"
   $env:EMBEDDING_PROVIDER = "hashing"
   python -m app.worker
   ```
   Mở Swagger UI tại `http://127.0.0.1:8000/docs` và OpenAPI schema tại `http://127.0.0.1:8000/openapi.json`.

### Khởi chạy Frontend (Closed Beta — Next.js)
Yêu cầu Node.js 20+. Frontend chạy ở `http://127.0.0.1:3000` và proxy `/api/*` sang backend (`API_INTERNAL_URL`, mặc định `http://127.0.0.1:8000`) để giữ cookie `SameSite=Lax` trên cùng site:
```powershell
cd frontend
npm install
# (Khi backend đổi /openapi.json, sinh lại type TypeScript tự động:)
npm run gen:types:live
# Chạy dev server:
npm run dev
```
Kiểm thử & build frontend:
```powershell
cd frontend
npm run typecheck
npm test
npm run build
```
*(Ghi chú riêng tư: không nhúng font/analytics bên thứ ba, không lưu nội dung đang viết vào `localStorage`/`IndexedDB`/URL, không có giao diện moderator/admin trong phạm vi closed beta.)*

### Thử luồng đầy đủ bằng Seed + Swagger UI (`/docs`)
1. Chạy `python -m app.scripts.seed_dev` và `python -m app.scripts.seed_stories` (nạp 40 câu chuyện **tổng hợp** + embedding).
2. Trên `/docs`, gọi `POST /api/v1/auth/login` với `member@afterhours.example` / `DevMemberPassword123!`. Trình duyệt tự lưu cookie `ah_session`; copy giá trị header `X-CSRF-Token` từ response.
3. Gọi `POST /api/v1/posts` (truyền header `X-CSRF-Token`) để đăng một câu chuyện tiếng Việt → nhận `201` (`status: published`) và worker tự chạy `embed_post`.
4. Gọi `GET /api/v1/posts/{post_id}/similar` → nhận tối đa 3 câu chuyện tương đồng (ẩn danh, chốt 24 giờ, không lộ `score`; lấy `items[0].post.id`).
5. Gọi `POST /api/v1/posts/{similar_post_id}/resonance` (bấm *"mình cũng vậy"*) hoặc `POST /api/v1/posts/{similar_post_id}/threads` (kèm header `X-CSRF-Token`) để gửi thư hồi đáp đầu tiên (`deliver_at` sau 60–120 phút).
6. Để thử kiểm duyệt/quản trị: đăng nhập `mod@afterhours.example` / `DevModeratorPassword123!` (TOTP secret dev: `JBSWY3DPEHPK3PXP`) hoặc `admin@afterhours.example` / `DevAdminPassword123!` (`JBSWY3DPEHPK3PXQ`), gọi `POST /api/v1/auth/mfa/verify` với mã 6 số sinh bằng `pyotp.TOTP(secret).now()`, sau đó gọi `/api/v1/moderation/cases`, `/api/v1/admin/users`, hoặc `/api/v1/admin/metrics`.

## Định nghĩa các chỉ số `GET /api/v1/admin/metrics`
Mọi chỉ số đọc từ bảng `events` (payload **không** chứa nội dung bài/thư hay PII) trong khoảng `[from, to]` (mặc định 30 ngày gần nhất):
- `posts_created`: tổng số sự kiện `story_created` trong `[from, to]`.
- `similar_shown`: tổng số lần gợi ý tương đồng trả về kết quả (`status = ready`, `items` không rỗng) trong `[from, to]`.
- `resonance_clicked`: tổng số sự kiện `resonance_clicked` trong `[from, to]`.
- `resonance_rate`: `resonance_clicked / similar_shown` (trả `0.0` nếu `similar_shown = 0`).
- `letters_sent`: tổng số sự kiện `letter_sent` (gồm cả thư #1 tạo thread và thư hồi đáp tiếp theo) trong `[from, to]`.
- `threads_started`: tổng số sự kiện `letter_sent` có `seq = 1` trong `[from, to]`.
- `thread_continued`: tổng số sự kiện `thread_continued` (khi tác giả bấm `accept` chuỗi thư) trong `[from, to]`.
- `thread_continue_rate`: `thread_continued / threads_started` (trả `0.0` nếu `threads_started = 0`).
- `d7_eligible_users`: số tài khoản tạo trong `[from, to]` và đã đủ ít nhất 7 ngày tuổi tại thời điểm hiện tại (`created_at <= now - 7 ngày`).
- `d7_returned_users`: số tài khoản thuộc `d7_eligible_users` đã phát sinh sự kiện `d7_return` (**đã quay lại từ ngày thứ 7 trở đi** sau đăng ký — tự động ghi duy nhất 1 lần khi tài khoản `active` có tương tác xác thực, payload chỉ chứa `{"days_since_signup": <số nguyên>}`, không chứa PII).
- `d7_return`: `d7_returned_users / d7_eligible_users` (tỷ lệ người dùng **đã quay lại từ ngày thứ 7 trở đi**; trả `0.0` nếu `d7_eligible_users = 0`).

## Chính sách xóa & ẩn danh hóa tài khoản
Khi người dùng gọi `DELETE /api/v1/auth/me`:
1. **Ngay lập tức:**
   - Xóa sạch dữ liệu nhận diện trực tiếp (PII): thay `users.email` thành `deleted+<uuid>@anonymized.invalid`, `users.password_hash` thành `!ANONYMIZED`, đặt `mfa_enabled = false`, scrub `profiles` (`nickname = deleted_<12hex>`, `avatar_url = NULL`, `bio = NULL`), xóa `user_mfa`, `auth_tokens`, `sessions`, `idempotency_keys`.
   - Mọi bài viết của người dùng chuyển sang `status = 'removed'` (và `is_anonymous = true`) và xóa toàn bộ `post_embeddings` tương ứng.
   - Mọi thread đang mở (`pending`/`active`) có sự tham gia của người dùng chuyển sang `status = 'closed'`, và mọi thư chờ (`pending`/`scheduled`/`in_review`) trong các thread đó chuyển sang `status = 'cancelled'`.
   - Xóa ngay toàn bộ lịch sử vớt chai thư (`daily_bottles`), nhận thư thất lạc (`unsent_pickups`), check-in đêm (`night_checkins`), thư gửi tương lai (`time_capsules`), đóng các phiên `blind_door_sessions` đang mở và ghi đè `blind_door_answers.content = '[đã xóa]'`.
   - Đẩy job nền `anonymize_user` để đảm bảo ghi `audit_logs` (`system.anonymize_user`) idempotent.
2. **Sau 30 ngày (job nền `purge_deleted_content`, idempotent):**
   - Ghi đè `content` của `posts` và `letter_messages` thuộc tài khoản đã xóa bằng chuỗi cố định `'[đã xóa]'`.
   - **Ngoại lệ:** nội dung đang thuộc một `moderation_cases` chưa `resolved` được giữ lại đến **30 ngày sau khi case được `resolved`** mới ghi đè `'[đã xóa]'`.
3. **Dữ liệu giữ lại (không chứa nội dung bài/thư):** `users.id` nội bộ, `users.status`, `users.invited_by_code_id` (liên kết truy vết mã mời, không chứa PII — **nhãn `invite_codes.label` tuyệt đối không được chứa email hay tên người nhận**), `user_sanctions`, và `audit_logs`.
4. **Sao lưu (Backup) DB:** bản sao lưu PostgreSQL giữ tối đa **30 ngày** rồi tự động xóa, và phải nêu rõ thời hạn này trong chính sách quyền riêng tư gửi người dùng.
5. **Lưu ý pháp lý:** *cần đối chiếu quy định bảo vệ dữ liệu cá nhân của Việt Nam trước khi ra mắt công khai.*

## Chế độ closed beta (duyệt tay)
Trong giai đoạn closed beta, hệ thống chạy hoàn toàn ở chế độ **duyệt tay (`SAFETY_MODE=manual_review`)**, đóng đăng ký công khai bằng **mã mời (`INVITE_ONLY=true`)**, và hỗ trợ **xác minh email thủ công (`EMAIL_PROVIDER=manual`)** mà chưa cần AI/LLM hay máy chủ SMTP. Toàn bộ mã nguồn Safety Agent/classifier hiện có vẫn được giữ nguyên và chỉ tắt qua cấu hình.

### Thứ tự cài đặt từ đầu đến mời người thử (Closed Beta)
1. **Cấu hình `.env.prod` cho closed beta:**
   - `APP_ENV=production`
   - `SAFETY_MODE=manual_review` (được phép ở production mà không cần `SAFETY_MODEL`; app từ chối khởi động nếu `SAFETY_MODE` bị bỏ trống)
   - `INVITE_ONLY=true` *(lưu ý: nếu bật `SAFETY_MODE=manual_review` mà để `INVITE_ONLY=false` ở production, hệ thống sẽ ghi cảnh báo rõ trong log)*
   - `EMAIL_PROVIDER=manual` (được phép ở production; `noop` vẫn bị chặn ở production)
   - `COOKIE_SECURE=true`, `SECRET_KEY` ngẫu nhiên ≥32 byte, `MFA_ENCRYPTION_KEY` ngẫu nhiên 32 byte, `CORS_ALLOWED_ORIGINS` theo domain thật.
2. **Chạy migration tuần tự (`001` → `006`):**
   ```powershell
   $env:PYTHONPATH = "backend"
   python -m app.db.migrate
   ```
3. **Tạo tài khoản `admin` / `moderator` bằng `create_staff.py`** (và hoàn tất `/api/v1/auth/mfa/setup` + `/confirm` ở lần đăng nhập đầu tiên):
   ```powershell
   python -m app.scripts.create_staff --email admin@domain.com --nickname admin_ops --role admin
   ```
4. **Khởi chạy API server và Worker nền** (2 tiến trình riêng biệt như mục *Triển khai Production*).
5. **Sinh mã mời (`AH-XXXX-XXXX`, bảng ký tự bỏ `0/O`, `1/I/L`, mặc định `max_uses=1`):**
   ```powershell
   # Mã dùng 1 lần (mặc định --max-uses 1), hết hạn sau 14 ngày:
   python -m app.scripts.invites create --as admin@domain.com --count 10 --max-uses 1 --expires-days 14 --label "dot-1"

   # Xem danh sách & trạng thái sử dụng mã mời:
   python -m app.scripts.invites list --as admin@domain.com

   # Thu hồi mã mời khi cần:
   python -m app.scripts.invites revoke --as admin@domain.com --id <invite_uuid>
   ```
   - **Lưu ý bảo mật & quyền riêng tư:** mã mời chỉ in **một lần** lúc tạo (DB chỉ lưu SHA-256 hash; không log mã mời ở `audit_logs`/log). Nhãn `--label` **không được chứa email hay tên người nhận** vì `users.invited_by_code_id` được giữ lại sau khi ẩn danh hóa tài khoản.
6. **Gửi mã mời + thông báo bản thử nghiệm cho người thử** để họ đăng ký qua `POST /api/v1/auth/register` kèm trường `invite_code` (nhập sai/hết hạn/hết lượt/bị thu hồi đều trả cùng một lỗi `400 VALIDATION_ERROR` với `details.field='invite_code'`, giới hạn 5 lần thử mã mời sai/giờ/IP).
7. **Xác minh email thủ công (`EMAIL_PROVIDER=manual`):**
   ```powershell
   # Liệt kê tài khoản chưa xác minh (ID rút gọn, email, thời điểm đăng ký, mã mời dùng):
   python -m app.scripts.verify_user --as admin@domain.com --pending

   # Xác minh 1 tài khoản (hỏi xác nhận trước khi chạy, ghi audit_logs via='cli'):
   python -m app.scripts.verify_user --as admin@domain.com --email nguoithu@example.com

   # Hoặc xác minh toàn bộ danh sách đang chờ (hỏi xác nhận trước khi chạy):
   python -m app.scripts.verify_user --as admin@domain.com --all-pending
   ```
8. **Hỗ trợ quên mật khẩu khi dùng `EMAIL_PROVIDER=manual`:**
   ```powershell
   python -m app.scripts.issue_reset_token --as admin@domain.com --email nguoithu@example.com
   ```
   - Lệnh in token **một lần** (DB chỉ lưu hash, hết hạn sau **1 giờ**, ghi `audit_logs` `via='cli'`). Admin gửi token cho người thử để họ tự đặt mật khẩu mới qua `POST /api/v1/auth/reset-password` (tự thu hồi mọi phiên cũ). **Admin không bao giờ biết hay đặt hộ mật khẩu.**

### Cách vận hành duyệt tay hằng ngày
1. **Luồng duyệt tay (`SAFETY_MODE=manual_review`):**
   - Mọi bài viết (`POST /api/v1/posts`) và mọi thư (`POST /api/v1/posts/{id}/threads`, `POST /api/v1/threads/{id}/messages`) vẫn chạy luật cứng `scan_rules`, chuyển ngay sang `in_review` (không chờ 5 giây), tạo `moderation_case` với mức ưu tiên:
     - **Priority 3** (khẩn): luật bắt cụm từ tự hại → tự động bật `support_recommended=true` và trả kèm payload `support` (`{message, items}`).
     - **Priority 2**: luật bắt thông tin liên lạc (`personal_info`) hoặc link/spam (`spam_scam`).
     - **Priority 1**: nội dung thông thường không dính luật.
   - `ai_results` ghi `model_name='rules-only'` và `rule_hits` (không lưu nội dung bài/thư).
2. **Kiểm tra tình trạng hàng đợi đầu/cuối ca:**
   ```powershell
   $env:PYTHONPATH = "backend"
   python -m app.scripts.queue_stats
   ```
   Lệnh in số lượng case đang mở (`open`) theo từng mức priority (`3 → 2 → 1 → 0`), tuổi của case cũ nhất, cùng số case `in_progress` / `escalated`.
3. **Duyệt nội dung qua dòng lệnh (CLI):**
   ```powershell
   $env:PYTHONPATH = "backend"
   python -m app.scripts.review_queue --as <email_moderator_hoac_admin>
   ```
   - Chỉ chạy cho tài khoản `active` có vai trò `moderator` hoặc `admin`.
   - Hiển thị lần lượt theo **priority giảm dần**, rồi **cũ nhất trước**; chỉ in loại, priority, `rule_hits` và nội dung (**không bao giờ** in email hay nickname).
   - Phím thao tác: `a` = approve (bài → `published` + tạo job `embed_post`; thư → `scheduled` giữ nguyên `deliver_at`), `r` = reject (`rejected`), `e` = escalate (chuyển admin), `s` = skip, `q` = thoát.
   - Áp dụng đầy đủ `CONFLICT_OF_INTEREST` (không được duyệt nội dung của chính mình) và ghi `audit_logs` (`mod.view_content`, `mod.resolve_case`, `mod.escalate_case`) kèm `metadata.via = "cli"`.
4. **Duy trì worker nền (`python -m app.worker`):** sau khi nhân sự bấm `a` duyệt bài/thư, worker nền sẽ chạy `embed_post` cho bài đã duyệt và tự động giao các thư `scheduled` đã đến hạn `deliver_at`.

### Mẫu thông báo cho người dùng thử nghiệm (Closed Beta)
> **Lưu ý về phiên bản thử nghiệm (Closed Beta) của AFTERHOURS:**
> - Đây là **bản thử nghiệm kín** dành cho nhóm nhỏ người tham gia sớm; tính năng và trải nghiệm có thể tiếp tục được điều chỉnh dựa trên phản hồi của bạn.
> - Để giữ không gian an toàn trong giai đoạn đầu, **mọi bài viết và thư qua lại đều được người vận hành xem xét thủ công (không kèm tên tài khoản hay email của bạn)** trước khi hiển thị hoặc gửi đi.
> - Thời gian giao thư thông thường là **60–120 phút**, nhưng trong bản thử nghiệm này **thư có thể đến muộn hơn** nếu người vận hành chưa kịp duyệt trong khung giờ đó.
> - Xin cảm ơn bạn đã đồng hành và kiên nhẫn cùng AFTERHOURS trong giai đoạn thử nghiệm!

### Phần AI (classifier / LLM) và điều kiện cần trước khi bật `SAFETY_MODE=auto`
Phần phân loại an toàn tự động bằng LLM/classifier (`backend/app/ai/safety/`) được giữ nguyên mã nguồn cho giai đoạn sau closed beta. Chỉ chuyển sang `SAFETY_MODE=auto` ở production khi đã đáp ứng đủ các điều kiện sau:
1. Đã chọn model Safety thật (`SAFETY_MODEL`), có API key/hạn mức ổn định và đảm bảo `SAFETY_DEV_STUB=false`.
2. Đã xây dựng bộ đánh giá mở rộng từ các ca thực tế (không chỉ dùng bộ seed ban đầu) và chạy `backend/app/ai/safety/eval_safety.py --fail-on-critical` đạt chuẩn (không bỏ sót các ca khủng hoảng / tự hại nghiêm trọng).
3. Đã có quy trình theo dõi định kỳ tỷ lệ `parse_ok`, false-positive / false-negative và giám sát hàng đợi `in_review` khi LLM lỗi hoặc quá hạn 5 giây.
4. Đã cập nhật thông báo & chính sách quyền riêng tư cho người dùng về việc nội dung được xử lý qua hệ thống phân loại tự động.

## Giới hạn đã biết
- **Thư bị `rejected` hoặc `cancelled` vẫn chiếm một số thứ tự `seq`:** do `letter_messages` ràng buộc `UNIQUE (thread_id, seq)` và trigger DB `trg_message_guard` yêu cầu `seq <= max_letters`, nếu một thư trong chuỗi bị Safety/moderator từ chối hoặc bị hủy thì vị trí `seq` đó không được cấp lại, nên tổng số thư thực sự giao tới tay đối phương trong chuỗi đó có thể ít hơn `THREAD_MAX_LETTERS`.

## Triển khai Production (Docker)
Image dùng chung cho cả API và Worker ([Dockerfile](Dockerfile)):
```bash
docker build -t afterhours-backend:latest .

# 1. Chạy migration tuần tự (1 lần trước khi rollout)
docker run --rm --env-file .env.prod afterhours-backend:latest python -m app.db.migrate

# 2. Chạy API server (sau reverse proxy HTTPS như Nginx/Caddy/ALB)
docker run -d --name afterhours-api --env-file .env.prod -p 8000:8000 afterhours-backend:latest

# 3. Chạy Worker nền (chạy cùng image, đổi CMD)
docker run -d --name afterhours-worker --env-file .env.prod afterhours-backend:latest python -m app.worker
```

## CHECKLIST BẮT BUỘC TRƯỚC KHI MỜI NGƯỜI DÙNG THẬT
- [ ] **Kiểm tra nguồn hỗ trợ khủng hoảng (`config/support_resources.json`):** mặc định có lời nhắn hỗ trợ chung (`message`, không chứa số điện thoại) và `"items": []` để tránh hiển thị đường dây chưa xác minh. Khi có danh sách đường dây hỗ trợ đã xác minh, điền bổ sung vào `"items"`.
- [ ] **Đặt rõ `SAFETY_MODE` (`manual_review` cho closed beta hoặc `auto` khi bật AI):** app từ chối khởi động ở `APP_ENV=production` nếu `SAFETY_MODE` bị bỏ trống hoặc `SAFETY_DEV_STUB=true`. Nếu dùng `SAFETY_MODE=auto`, bắt buộc cấu hình `SAFETY_MODEL` thật và chạy `backend/app/ai/safety/eval_safety.py --fail-on-critical` trước khi lên production.
- [ ] **Chọn model embedding thật và hiệu chỉnh `SIMILAR_THRESHOLD`:** `SIMILAR_THRESHOLD=0.0` mặc định **chỉ để dev** và `EMBEDDING_PROVIDER=hashing` chỉ để test offline. Bắt buộc chọn model (`EMBEDDING_PROVIDER=st:<tên-model>` khớp `EMBEDDING_DIM=1024` hoặc migration đổi chiều + embed lại) và chạy `backend/app/ai/similarity/eval_similarity.py` trên corpus thật để chốt `SIMILAR_THRESHOLD`.
- [ ] **Cấu hình email (`EMAIL_PROVIDER=smtp` hoặc `manual` cho closed beta):** ở closed beta có thể đặt `EMAIL_PROVIDER=manual` (xác minh bằng `verify_user` và cấp reset token bằng `issue_reset_token`). Khi mở rộng cần chuyển sang `EMAIL_PROVIDER=smtp` và điền `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS=true`, `SMTP_FROM_EMAIL`, `APP_BASE_URL`. App từ chối `EMAIL_PROVIDER=noop` khi `APP_ENV=production`.
- [ ] **Cấu hình khóa bảo mật production:** `APP_ENV=production`, `COOKIE_SECURE=true` (app từ chối khởi động nếu `COOKIE_SECURE=false` ở production), `SECRET_KEY` ngẫu nhiên ≥32 byte, `MFA_ENCRYPTION_KEY` ngẫu nhiên 32 byte (64 hex hoặc base64), và danh sách origin cụ thể trong `CORS_ALLOWED_ORIGINS` (không dùng `*`).
- [ ] **Thiết lập sao lưu (backup) PostgreSQL định kỳ (giữ tối đa 30 ngày rồi tự xóa)**, kiểm tra quy trình khôi phục (`pg_dump` / snapshot + lưu riêng `MFA_ENCRYPTION_KEY`), và nêu rõ thời hạn sao lưu 30 ngày trong chính sách quyền riêng tư.
- [ ] **Tạo tài khoản `moderator`/`admin` bằng `create_staff.py`:** chạy `python -m app.scripts.create_staff --email ... --nickname ... --role admin` (tuyệt đối không chạy `seed_dev.py` hay `seed_stories.py` ở production), sau đó yêu cầu từng nhân sự hoàn tất `/api/v1/auth/mfa/setup` + `/confirm` ở lần đăng nhập đầu tiên.
- [ ] **Đối chiếu pháp lý:** đối chiếu chính sách xóa/ẩn danh hóa dữ liệu với quy định bảo vệ dữ liệu cá nhân của Việt Nam trước khi ra mắt công khai.

## Chạy kiểm thử
Đảm bảo PostgreSQL (`docker compose up -d`) đang chạy (`conftest.py` tự tạo DB test từ `TEST_DATABASE_URL`, mặc định `postgresql://afterhours:afterhours_dev_pw@localhost:5432/afterhours_test`), sau đó chạy:
```powershell
pytest
```
