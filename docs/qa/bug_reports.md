# AFTERHOURS — Sample Bug Reports (Real Defects Found & Verified)

Tài liệu ghi nhận **6 lỗi thực tế** được phát hiện trong quá trình xây dựng và kiểm thử AFTERHOURS, trình bày theo chuẩn báo cáo lỗi QA thực chiến (Severity / Priority, Environment, Steps to Reproduce, Actual vs Expected, Root Cause, Fix & Regression Verification).

---

## BUG-001 — Tài khoản dev seeded dùng tên miền `.local` bị Pydantic `EmailStr` từ chối khi đăng nhập
- **Severity:** High · **Priority:** P1 · **Status:** Closed (Verified)
- **Module:** Authentication / Dev Seeding (`backend/app/scripts/seed_dev.py`)
- **Environment:** Python 3.12 · FastAPI · Pydantic v2 (`email-validator`) · PostgreSQL 16
- **Steps to Reproduce:**
  1. Chạy `python -m app.scripts.seed_dev` để tạo tài khoản thử nghiệm (`member@afterhours.local`).
  2. Gửi `POST /api/v1/auth/login` với `{"email": "member@afterhours.local", "password": "DevMemberPassword123!"}`.
- **Actual Result:** API trả `400 VALIDATION_ERROR` với lỗi xác thực `EmailStr` từ chối TLD đặc biệt `.local` (RFC 6762), khiến không thể đăng nhập bằng tài khoản dev đã seed.
- **Expected Result:** Mọi tài khoản trong `DEV_ACCOUNTS` phải vượt qua schema `LoginRequest` và đăng nhập thành công (`200 OK`).
- **Root Cause:** `email-validator` phiên bản mới coi `.local` là special-use domain không hợp lệ cho `EmailStr`.
- **Fix & Regression Verification:** Đổi tên miền dev sang `@afterhours.example` (RFC 2606 reserved example domain) và bổ sung regression assertion kiểm tra mọi `DEV_ACCOUNTS` qua `LoginRequest` trong `backend/tests/test_migrations.py`.

---

## BUG-002 — Hồi quy hợp đồng dữ liệu ở `JobWorker.run_expiry_pass()` làm vỡ bộ test hồi quy giao thư
- **Severity:** Medium · **Priority:** P1 · **Status:** Closed (Verified)
- **Module:** Background Worker (`backend/app/core/delivery_service.py`)
- **Environment:** `pytest` full regression suite (`110` tests) · PostgreSQL 16
- **Steps to Reproduce:**
  1. Mở rộng `expire_stale_threads()` để tự động hết hạn thêm bảng `blind_door_sessions` (migration `006`) và trả về `{"declined": 0, "closed": 0, "expired_doors": 0}`.
  2. Chạy bộ regression `pytest backend/tests/test_phase3_threads_and_delivery.py`.
- **Actual Result:** Ca test `test_thread_decline_close_expiry_and_delivery_recheck_on_suspended_sender` thất bại (`AssertionError: {'closed': 0, 'declined': 0, 'expired_doors': 0} == {'closed': 0, 'declined': 0}`).
- **Expected Result:** Thêm logic hết hạn cho *3 Cánh Cửa* không được phá vỡ contract trả về đã chốt của hàm `expire_stale_threads()`.
- **Root Cause:** Thay đổi cấu trúc dict trả về của hàm nội bộ đang được test hồi quy kiểm tra so khớp tuyệt đối.
- **Fix & Regression Verification:** Giữ nguyên khóa trả về `{"declined", "closed"}` trong khi vẫn thực thi câu lệnh `UPDATE blind_door_sessions SET status = 'expired'` trong cùng transaction; xác minh lại toàn bộ `9/9` tests thuộc `test_phase3_threads_and_delivery.py` và `test_flagship_night_post_office.py` đều `PASSED`.

---

## BUG-003 — `POST /api/v1/auth/demo-login` gây lỗi `500 UndefinedColumn` do sai tên cột `confirmed_18_at`
- **Severity:** High · **Priority:** P0 · **Status:** Closed (Verified)
- **Module:** Portfolio Live-Demo Authentication (`backend/app/routers/auth.py`)
- **Environment:** `DEMO_MODE=true`, `APP_ENV=test`, PostgreSQL 16
- **Steps to Reproduce:**
  1. Khởi chạy app với `DEMO_MODE=true` (môi trường staging/test).
  2. Gửi `POST /api/v1/auth/demo-login`.
- **Actual Result:** Máy chủ ném ngoại lệ `psycopg.errors.UndefinedColumn: column "is_18_confirmed_at" of relation "users" does not exist` và trả `500 INTERNAL_ERROR`.
- **Expected Result:** Tạo hoặc tái sử dụng tài khoản `demo@afterhours.example`, thiết lập cookie `ah_session` + `ah_csrf`, và trả `200 OK`.
- **Root Cause:** Câu lệnh SQL viết nhầm tên cột `is_18_confirmed_at` thay vì `confirmed_18_at` và thiếu `terms_accepted_at` (`NOT NULL`) định nghĩa trong `database/001_init.sql`.
- **Fix & Regression Verification:** Sửa câu lệnh `INSERT INTO users` khớp đúng schema (`confirmed_18_at`, `terms_version`, `terms_accepted_at`); chạy lại `backend/tests/test_portfolio_readiness.py` đạt `2/2 PASSED`.

---

## BUG-004 — Readiness probe `GET /ready` bị treo 30 giây thay vì fail-fast khi DB ngắt kết nối
- **Severity:** Medium · **Priority:** P1 · **Status:** Closed (Verified)
- **Module:** Database Pool & Readiness Probe (`backend/app/db/pool.py`, `backend/app/main.py`)
- **Environment:** FastAPI + `psycopg_pool.ConnectionPool` · Windows/Linux
- **Steps to Reproduce:**
  1. Đóng pool DB hoặc ngắt kết nối tới container PostgreSQL.
  2. Gọi `GET /ready`.
- **Actual Result:** Request bị treo tới `30` giây (mặc định `timeout` của `psycopg_pool`) trước khi ném lỗi và trả `503`, gây timeout ở load balancer / Kubernetes probe.
- **Expected Result:** `/ready` phải phát hiện lỗi và trả `503 {"status": "degraded", "database": "unreachable"}` trong vòng `≤ 2` giây.
- **Root Cause:** `Database.connection()` chưa hỗ trợ truyền tham số `timeout` tùy biến cho health probe.
- **Fix & Regression Verification:** Thêm tham số `timeout: float | None = None` vào `Database.connection()` và gọi `db.connection(timeout=2.0)` trong `/ready`; xác minh bằng `test_readiness_probe_ok_and_503_when_db_unreachable` hoàn tất dưới `1` giây.

---

## BUG-005 — Lệch kiểu dữ liệu OpenAPI giữa trường mảng có default ở Pydantic và TypeScript strict mode
- **Severity:** Medium · **Priority:** P2 · **Status:** Closed (Verified)
- **Module:** Frontend API Types (`frontend/src/app/tonight/page.tsx`, `doors/page.tsx`, `bottle/page.tsx`)
- **Environment:** Next.js 15 · TypeScript `5.8.3` (`strict: true`) · `openapi-typescript 7.13.0`
- **Steps to Reproduce:**
  1. Export OpenAPI từ các schema Pydantic dùng `Field(default_factory=list)` (ví dụ `sessions`, `journeys`, `mood_options`).
  2. Sinh `api-types.ts` và chạy `npm run typecheck`.
- **Actual Result:** `tsc --noEmit` báo 10 lỗi `TS18048` / `TS2488` vì các thuộc tính mảng có default được OpenAPI đánh dấu optional (`?: T[]`).
- **Expected Result:** Frontend xử lý an toàn trường optional (`?? []`) và `tsc --noEmit` đạt `0` lỗi.
- **Root Cause:** Pydantic v2 không đưa các field có `default_factory` vào mảng `required` của JSON Schema.
- **Fix & Regression Verification:** Bổ sung fallback an toàn `?? []` / `?? 0` tại các màn hình mới và khóa cổng kiểm tra bằng job `frontend` + `OpenAPI drift check` trong `.github/workflows/ci.yml`.

---

## BUG-006 — Thứ tự kiểm tra `blocked` vs `THREAD_NOT_OPEN` khi gửi thư trong thread đã bị chặn
- **Severity:** High · **Priority:** P1 · **Status:** Closed (Verified)
- **Module:** Authorization / Threads (`backend/app/core/policy.py`, `backend/app/routers/threads.py`)
- **Environment:** `pytest` security test suite
- **Steps to Reproduce:**
  1. User A và User B đang có chuỗi thư `active`.
  2. User B bấm **Chặn** (`POST /api/v1/threads/{id}/block`) khiến `thread.status = 'blocked'`.
  3. User A gửi thư mới (`POST /api/v1/threads/{id}/messages`).
- **Actual Result (trước khi fix):** Nếu kiểm tra `status != 'active'` trước `blocked_pairs`, API trả `409 THREAD_NOT_OPEN` thay vì `403 ACTION_NOT_ALLOWED`, làm sai đặc tả bộ test bắt buộc ở `api_spec.md §14`.
- **Expected Result:** Luôn trả `403 ACTION_NOT_ALLOWED` chung chung (không tiết lộ ai chặn ai).
- **Root Cause:** Thứ tự điều kiện bảo vệ trong `authorize_thread_message_send` kiểm tra trạng thái mở trước trạng thái chặn.
- **Fix & Regression Verification:** Đảo thứ tự kiểm tra `status == 'blocked' or is_blocked(...)` lên trước `status != 'active'` trong `PolicyService.authorize_thread_message_send`; xác minh qua `test_mid_thread_block_cancels_scheduled_letter_and_returns_403_action_not_allowed`.

