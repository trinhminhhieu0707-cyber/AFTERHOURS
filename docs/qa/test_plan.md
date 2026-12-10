# AFTERHOURS — Master Test Plan (QA Strategy)

| Trường | Thông tin |
| --- | --- |
| **Dự án (SUT)** | AFTERHOURS — Bưu Điện Đêm (18+ Anonymous Stories, Unsent Letters, 3 Blind Doors & Delayed Letters) |
| **Phạm vi phiên bản** | MVP + Closed Beta (`manual_review` / `invite_only`) + Night Post Office (`005`, `006`) + Mobile PWA |
| **Stack kỹ thuật** | FastAPI (72 endpoints) · PostgreSQL 16 + `pgvector` · Background Worker (`SKIP LOCKED`) · Next.js 15 App Router |
| **Chuẩn tài liệu** | Tham chiếu cấu trúc ISTQB / IEEE 829 rút gọn cho dự án Agile thực tế |

---

## 1. Mục tiêu kiểm thử (Test Objectives)
1. Xác minh toàn bộ luồng nghiệp vụ cốt lõi hoạt động chính xác theo đặc tả ([docs/api_spec.md](../api_spec.md)) và hợp đồng OpenAPI ([frontend/openapi.json](../../frontend/openapi.json)).
2. Đảm bảo **không có lỗ hổng bảo mật & riêng tư nghiêm trọng**: chống IDOR (trả `404`), không rò rỉ PII (email/user_id/nickname của bài ẩn danh), bảo vệ CSRF/HttpOnly cookie, lọc nội dung khủng hoảng fail-safe, không lưu nháp bài viết vào `localStorage`/`sessionStorage`/`IndexedDB`.
3. Xác minh **tính toàn vẹn dữ liệu khi chạy đồng thời (Concurrency)**: 2 worker giao thư song song chỉ giao đúng 1 lần, 2 người dùng dùng chung mã mời `max_uses=1` chỉ 1 người thành công, 2 người ghép cặp *3 Cánh Cửa* không trùng phiên.
4. Xác minh trải nghiệm người dùng thực tế trên cả **Desktop và Mobile Viewport (`390×844` / PWA)**.

---

## 2. Phạm vi kiểm thử (Scope)

### Trong phạm vi (In-Scope)
- **Authentication & Security:** Đăng ký (`18+`, `invite_code`), Đăng nhập, Phiên làm việc, Xác minh email (`smtp` / `manual`), Quên & Đặt lại mật khẩu, MFA (TOTP + AES-256-GCM + step-up 15 phút), Xóa tài khoản & Ẩn danh hóa 2 giai đoạn (ngay lập tức + purge sau 30 ngày).
- **Content & Safety Pipeline:** Đăng bài (`story` / `letter` / `unsent`), Nightly Prompt, Safety Agent 3 lớp (`auto` fail-safe 5s + `manual_review` rules-only + CLI duyệt tay `review_queue`), hỗ trợ khủng hoảng (`support_resources`).
- **Discovery & Delayed Letters:** Truyện song song (`pgvector` chốt 24h, không lộ score), 3 sắc thái đồng cảm, Quy tắc 3 chống cào dữ liệu, Chai thư mỗi ngày, Bưu Điện Thư Thất Lạc (`3/đêm`, `unsent_proxy`), Thư chậm (`60–120m` → `5–15m` khi active, đồng thuận mở rộng `+6` tối đa `18`), Chặn hai chiều, Hết hạn tự động.
- **3 Cánh Cửa Trong Bóng Tối:** Ghép cặp bất đồng bộ (`FOR UPDATE SKIP LOCKED`), lọc luật cứng tức thì (`scan_rules`), bất biến **đồng mở khóa** (`partner_answer = null` trước khi cả 2 gửi), chuyển đổi sang chuỗi thư, Báo cáo & Chặn.
- **Night Post Office & PWA:** Khóa mềm khung giờ đêm (`22:00–05:00` VN), Ô cửa sổ sáng đèn + gửi tia ấm, Vé Đêm PNG xuất cục bộ bằng Canvas, Time Capsule (`7/30/90` ngày), Âm thanh nền Web Audio cục bộ, Mobile PWA (`manifest.webmanifest`, responsive bottom nav).
- **Operations & Reliability:** `/health`, `/ready` (DB connectivity 503 fast-fail), `DEMO_MODE` production boot guard, Rate Limit (`429 Retry-After`), Idempotency-Key (`24h`), OpenAPI Contract Drift Check.

### Ngoài phạm vi (Out-of-Scope)
- Kiểm thử chất lượng mô hình ngôn ngữ bên thứ ba (Anthropic live API) — thay bằng đánh giá offline qua `eval_safety.py` và LLM stub/fault injection.
- Kiểm thử thâm nhập hạ tầng mạng/cloud của nhà cung cấp (VPS/Vercel/Render).

---

## 3. Chiến lược kiểm thử — Test Pyramid

| Tầng kiểm thử | Công cụ | Số lượng / Phạm vi | Mục tiêu chính |
| --- | --- | --- | --- |
| **1. Unit & Static Privacy Tests** | `pytest` (AI modules) + `Vitest` (`frontend`) | `32` AI tests + `11` Frontend tests | Luật cứng Safety, chấm điểm Similarity, CSRF/Idempotency client, quét tĩnh cấm `localStorage` & tài nguyên ngoài. |
| **2. API & DB Integration / Security / Concurrency** | `pytest` + `TestClient` + PostgreSQL 16 (`pgvector`) + `ManualClock` | **`80`** integration tests (`112` tổng backend) | Kiểm tra SQL thật, DB triggers, `PolicyService`, IDOR `404`, CSRF, Rate Limit, 2 worker song song, 30-day purge. |
| **3. API Exploratory & Regression** | **Postman Collection v2.1** ([afterhours.postman_collection.json](afterhours.postman_collection.json)) | `17` requests kèm `pm.test` scripts | Demo kiểm thử API trực quan (positive/negative/security/privacy assertions). |
| **4. End-to-End Browser UI (Desktop + Mobile)** | **Playwright (POM)** ([frontend/e2e/](../../frontend/e2e)) | `4` specs (gồm multi-user 2 trình duyệt & Mobile `390×844`) | Xác minh luồng thật từ trình duyệt → Next.js proxy → FastAPI → PostgreSQL, gồm tải ảnh PNG thật & kiểm tra DOM ẩn danh. |
| **5. Manual & Exploratory QA** | Checklist & Ma trận `72` Test Cases ([test_cases.csv](test_cases.csv)) | `72` TCs có RTM ánh xạ | Kiểm tra trải nghiệm cảm xúc, thông điệp tiếng Việt dịu nhẹ, biên giới đầu vào và luồng bất thường. |

---

## 4. Môi trường & Dữ liệu kiểm thử (Test Environment & Test Data)
- **Database:** PostgreSQL 16 + `pgvector` (Docker container `pgvector/pgvector:pg16`); DB `afterhours_test` được truncate sạch bảng biến động giữa mỗi test case (`autouse=True` trong `conftest.py`), giữ nguyên `schema_migrations` và `topics`.
- **Thời gian tất định:** Dùng `ManualClock` (tiêm qua `create_app(..., clock=clock)`) để test chính xác độ trễ `60–120` phút, `5–15` phút, khóa mềm `14:30` vs `23:15` VN, hết hạn `7/30` ngày, `d7_return`, và `purge_deleted_content` sau `30` ngày mà không cần `sleep`.
- **Dữ liệu tổng hợp:** Tuyệt đối không dùng dữ liệu người dùng thật; dùng tài khoản dev (`@afterhours.example`) và `seed_stories.py` (40 câu chuyện tổng hợp tiếng Việt).

---

## 5. Tiêu chí Vào / Ra & Tạm dừng (Entry, Exit & Suspension Criteria)
- **Entry Criteria:** Migration `001`→`006` chạy sạch không lỗi trên DB trắng; `/health` và `/ready` trả `200`; `frontend/openapi.json` khớp backend (`0` drift).
- **Exit Criteria (Release Gate):**
  - `100%` test case mức `P0` (Security, Privacy, Auth, Core Flows) đạt `PASS`.
  - `0` lỗi mức `Blocker` / `Critical` còn mở.
  - Toàn bộ GitHub Actions CI (`pytest` + OpenAPI drift + `tsc` + `Vitest` + `next build`) đạt xanh.
  - Toàn bộ Playwright E2E specs (`Desktop` + `Mobile`) đạt xanh.
- **Suspension Criteria:** Dừng vòng kiểm thử UI/E2E ngay nếu phát hiện rò rỉ PII (email/user_id/partner_answer lộ trước khi mở khóa), lỗi `500` ở endpoint Auth/Write, hoặc hỏng migration DB.

---

## 6. Quản lý rủi ro (Risk Register & Mitigation)

| Rủi ro | Mức độ | Biện pháp kiểm thử giảm thiểu |
| --- | --- | --- |
| Rò rỉ danh tính bài ẩn danh hoặc câu trả lời *3 Cánh Cửa* chưa mở khóa | **Critical** | Test khẳng định `user_id`/`email`/`nickname` vắng mặt trong JSON; test E2E 2 trình duyệt kiểm tra DOM trước và sau đồng mở khóa. |
| Lỗi kiểm duyệt tự hại (Crisis) bị lọt đăng công khai | **Critical** | Luật cứng `scan_rules` chặn tầng đầu, fail-safe LLM về `in_review`, test `eval_safety.py --fail-on-critical`, test Crisis ở cả Posts, Threads và 3 Cánh Cửa. |
| Race condition giao trùng thư / ghép trùng cặp / dùng quá lượt mã mời | **High** | Dùng `SELECT ... FOR UPDATE SKIP LOCKED` & khóa dòng; có test đa luồng (`ThreadPoolExecutor`) cho 2 worker giao thư và 2 user tranh mã mời. |
| Lệch contract API giữa Backend Python và Frontend TypeScript | **Medium** | Sinh type tự động bằng `openapi-typescript` và chạy bước OpenAPI drift check trong CI mỗi khi push/PR. |
| Rò rỉ bản nháp riêng tư vào bộ nhớ trình duyệt | **High** | Test tĩnh Vitest quét toàn bộ mã nguồn `frontend/src/` + kiểm tra `localStorage.length === 0` trực tiếp trong Playwright E2E. |
