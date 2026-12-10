# AFTERHOURS — Đặc tả API v1 (MVP)
Đặc tả các endpoint HTTP/JSON bám theo schema trong `database/`. Mọi endpoint nằm dưới `/api/v1`.

## 1. Quy ước chung
- **Định dạng:** JSON UTF-8, thời gian ISO 8601 UTC, id là UUID.
- **Xác thực:** cookie phiên `ah_session` (httpOnly, Secure, SameSite=Lax). DB chỉ lưu hash của token. Mọi request ghi (POST, PATCH, DELETE) cần header `X-CSRF-Token`.
- **Phân trang:** `?limit=20&cursor=...` (tối đa 50). Phản hồi: `{ items: [...], next_cursor: string | null }`.
- **Idempotency:** header `Idempotency-Key` cho `POST /posts`, `POST /posts/{id}/threads`, `POST /threads/{id}/messages`, lưu 24 giờ để tránh gửi trùng khi mạng chậm.
- **Lỗi:** `{ error: { code, message, details?, request_id } }`. Client dựa vào code, không dựa vào message.
- **Cấu hình (biến môi trường):** `DELIVERY_DELAY_MIN_MINUTES=60`, `DELIVERY_DELAY_MAX_MINUTES=120`, `THREAD_MAX_LETTERS=6`, `THREAD_PENDING_TTL_DAYS=7`, `THREAD_IDLE_TTL_DAYS=30`, `SIMILAR_MAX=3`, `SIMILAR_THRESHOLD` (hiệu chỉnh qua `eval_similarity.py`).
- **Độ trễ giao thư:** `deliver_at = now + ngẫu nhiên đều trong 60–120 phút`. Dùng dải ngẫu nhiên thay vì cố định để người ngoài không suy ra thời điểm người kia viết từ thời điểm mình nhận thư.
- **Không có endpoint /ai/* công khai.** Safety Agent, phân loại chủ đề và embedding chạy trong job nền. Moderator xem kết quả AI qua chi tiết case.

## 2. Ký hiệu quyền
- `P`: Không cần đăng nhập
- `M`: Member đã đăng nhập, status = active
- `M✓`: Member đã xác minh email (bắt buộc cho mọi hành động ghi nội dung)
- `Mod`: moderator hoặc admin, đã bật MFA
- `Admin`: admin, đã xác thực MFA trong 15 phút gần nhất
- `Owner`: chủ của tài nguyên

## 3. Quy tắc truy cập dùng chung
- Viết thành một policy service, mọi route gọi lại, không route nào tự viết logic quyền riêng.
- Không lộ danh tính. Không response nào gửi cho người dùng thường chứa `user_id`, `email` hay `nickname` của người khác khi bài ẩn danh. Người dùng không có cách tra cứu người khác: không có endpoint hồ sơ công khai, không có tìm kiếm người dùng.
- Che bằng 404. Tài nguyên của người khác mà bạn không được xem trả `404 NOT_FOUND`, không trả 403, để không xác nhận tài nguyên có tồn tại.
- Đọc bài của người khác (`GET /posts/{id}`) chỉ khi bài `published` và hệ thống đã đưa bài đó tới bạn: có dòng trong `similar_impressions` của bạn, hoặc bạn là thành viên một thread của bài. Quy tắc này chống cào dữ liệu theo ID và giữ nguyên tắc viết trước mới được đọc.
- Chặn (hai chiều, qua `blocked_pairs`): bài của nhau biến mất khỏi gợi ý, không tạo được thread mới; thread đang có chuyển `blocked` và thư chưa giao bị `cancelled`. Hành động bị chặn trả `403 ACTION_NOT_ALLOWED` chung chung, không nói rõ là do bị chặn.
- Trạng thái tài khoản. `suspended` hoặc `banned`: mọi endpoint trả `403 ACCOUNT_RESTRICTED`, trừ `GET /auth/me`, `POST /auth/logout`, `GET /support-resources`.
- Nội dung chưa duyệt (`pending`, `in_review`, `crisis`, `rejected`, `removed`) chỉ chủ bài và moderator thấy.
- Hành động ghi nội dung cần email đã xác minh (`M✓`).

## 4. Authentication (/auth)
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `POST /auth/register` | P | `{email, password (≥10 ký tự), nickname, confirm_18: true, terms_version, invite_code?}` | 201 `{user: {id, email, nickname, email_verified}}`, set cookie | 400 VALIDATION_ERROR (gồm sai/thiếu/hết hạn/hết lượt/thu hồi mã mời khi `INVITE_ONLY=true` với `details: {field: "invite_code"}` và thông báo chung), 400 AGE_NOT_CONFIRMED, 409 EMAIL_TAKEN, 409 NICKNAME_TAKEN, 429 RATE_LIMITED |
| `POST /auth/login` | P | `{email, password}` | 200 `{user}` + cookie | 401 INVALID_CREDENTIALS, 403 ACCOUNT_RESTRICTED, 429 RATE_LIMITED |
| `POST /auth/logout` | M | — | 204 | — |
| `GET /auth/me` | M | — | 200 `{id, email, nickname, role, email_verified, status}` | 401 UNAUTHENTICATED |
| `POST /auth/verify-email` | P | `{token}` | 204 | 400 TOKEN_INVALID_OR_EXPIRED |
| `POST /auth/resend-verification` | M | — | 202 | 429 RATE_LIMITED |
| `POST /auth/forgot-password` | P | `{email}` | 202 luôn luôn | 429 RATE_LIMITED |
| `POST /auth/reset-password` | P | `{token, new_password}` | 204 | 400 TOKEN_INVALID_OR_EXPIRED |
| `GET /auth/sessions` | M | — | 200 `{items: [{id, user_agent, created_at, last_seen_at, current}]}` | — |
| `DELETE /auth/sessions/{id}` | M Owner | — | 204 | 404 NOT_FOUND |
| `DELETE /auth/me` | M | `{password}` | 202, status = deleted | 401 INVALID_CREDENTIALS |

## 5. Hồ sơ, chủ đề, hỗ trợ
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `GET /profiles/me` | M | — | `{nickname, avatar_url, bio}` | — |
| `PATCH /profiles/me` | M✓ | `{nickname?, avatar_url?, bio?}` | 200 | 409 NICKNAME_TAKEN |
| `GET /topics` | M | — | `{items: [{id, slug, name}]}` | — |
| `GET /support-resources` | P | — | `{message, items: [{name, description, contact, hours?}]}` (từ `config/support_resources.json`; `message` là lời nhắn hỗ trợ chung, không chứa số điện thoại, để frontend hiển thị cố định ở màn hình viết bài/viết thư) | — |

*Cố ý không có `GET /profiles/{id}`: người dùng không xem được hồ sơ người khác.*

## 6. Bài viết (/posts)
Không có feed. Người dùng chỉ thấy bài của người khác thông qua gợi ý tương đồng (mục 7).

| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `POST /posts` | M✓ | `{type: story \| letter, content, topic_id?, is_anonymous, prompt_key?, unsent_recipient?, allow_proxy_reply?}` | 201 hoặc 202 | 400 VALIDATION_ERROR, 429 RATE_LIMITED |
| `GET /posts/mine` | M | `?status=&limit&cursor` | `{items: [{id, type, status, excerpt, created_at, published_at}]}` | — |
| `GET /posts/{id}` | M, Owner / quy tắc 3 | — | Chi tiết bài | 404 NOT_FOUND |
| `DELETE /posts/{id}` | M Owner | — | 204 | 404 NOT_FOUND, 409 POST_ALREADY_REMOVED |

- **Luồng POST /posts:** lưu `pending`, tạo job `safety_check`, backend chờ kết quả tối đa 5 giây.
- **Có kết quả:** trả 201 `{id, status, ...}`. `published` thì tạo job embed. `in_review` thì báo bài đang được xem xét (trả kèm `support: {message, items: [...]}` nếu `support_recommended=true`). `crisis` thì trả kèm `support: {message, items: [...]}` lấy từ support resources, bài không công khai.
- **Quá 5 giây:** trả 202 `{id, status: pending}`, client gọi `GET /posts/{id}` để theo dõi.
- **Safety lỗi hoặc parse lỗi:** chuyển `in_review` (fail-safe, không bao giờ mặc định published).
- **Response cho chủ bài:** `{id, type, content, topic, is_anonymous, status, created_at, published_at, support?}`.
- **Response cho người khác (theo quy tắc 3):** `{id, type, content, topic, published_at, author: {nickname} | null, resonated_by_me}`. `author` là null khi bài ẩn danh.
- **Xóa bài:** status = `removed`. Thread `pending` của bài chuyển `declined` và thư chưa giao bị `cancelled`. Thread `active` vẫn tiếp tục.

## 7. Gợi ý tương đồng và resonance
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `GET /posts/{id}/similar` | M Owner của bài nguồn | — | `{status, items: [{impression_id, post, resonated_by_me}]}` | 404 NOT_FOUND, 409 POST_NOT_PUBLISHED |
| `POST /posts/{id}/resonance` | M✓ | `{from_post_id?, kind?: me_too \| warm_hug \| thank_you}` | 201 | 404 NOT_FOUND, 409 ALREADY_RESONATED, 403 CANNOT_RESONATE_OWN_POST |
| `DELETE /posts/{id}/resonance` | M✓ | — | 204 | 404 NOT_FOUND |
| `POST /impressions/{id}/feedback` | M Owner | `{value: relevant \| not_relevant}` | 204 | 404 NOT_FOUND |
| `POST /posts/{id}/block-author` | M✓ | — | 204 | 404 NOT_FOUND |

- **Quy tắc cho similar:** Kết quả được chốt 24 giờ (ghi vào `similar_impressions`). Lọc: bài của chính mình, tài khoản bị chặn hai chiều, bài không published, bài dưới `SIMILAR_THRESHOLD`. `no_match_yet`: trả về khi chưa có câu chuyện phù hợp.
- `block-author` chặn tác giả của một bài mà không để lộ danh tính; dùng được với bài bạn được xem theo quy tắc 3.

## 8. Thư qua lại (/threads)
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `POST /posts/{id}/threads` | M✓ | `{content}` | 201 `{thread: {id, status: pending}, message: {...}}` | 404 NOT_FOUND, 403 CANNOT_REPLY_OWN_POST, 409 THREAD_EXISTS, 429 RATE_LIMITED |
| `GET /threads` | M | `?status=&limit&cursor` | `{items: [{id, status, role, post_excerpt, last_delivered_at, unread_count}]}` | — |
| `GET /threads/{id}` | M thành viên | — | `{id, status, role, max_letters, post, messages}` | 404 NOT_FOUND |
| `POST /threads/{id}/accept` | Tác giả | — | 200 `{status: active}` | 409 THREAD_NOT_PENDING, 409 FIRST_LETTER_NOT_DELIVERED |
| `POST /threads/{id}/decline` | Tác giả | — | 200 `{status: declined}` | 409 THREAD_NOT_PENDING |
| `POST /threads/{id}/messages` | M✓ thành viên | `{content}` | 201 `{id, seq, status: pending, deliver_at}` | 409 THREAD_NOT_OPEN, 409 MESSAGE_IN_FLIGHT, 409 THREAD_LIMIT_REACHED |
| `POST /threads/{id}/messages/{mid}/read` | Người nhận | — | 204 | 404 NOT_FOUND |
| `POST /threads/{id}/close` | M thành viên | — | 200 `{status: closed}` | 409 THREAD_NOT_OPEN |
| `POST /threads/{id}/extend` | M✓ thành viên | — | 200 `{status, max_letters, extended, extend_requested_by_me, extend_requested_by_counterparty}` | 409 THREAD_NOT_OPEN, 409 THREAD_LIMIT_REACHED, 403 ACTION_NOT_ALLOWED |
| `POST /threads/{id}/block` | M thành viên | — | 204 | 404 NOT_FOUND |

- **Quy tắc:** `GET /threads` chỉ hiện thread cho tác giả khi thư số 1 đã `delivered`. Thư của đối phương chỉ hiện khi đã giao.
- **Giao thư & Nhịp trao đổi:** thư #1 giữ độ trễ `60–120` phút; sau khi tác giả `accept` mở thread `active`, các thư hồi đáp tiếp theo có độ trễ `5–15` phút (`ACTIVE_DELIVERY_DELAY_MIN_MINUTES`..`MAX`). Worker chạy mỗi phút, chọn thư scheduled có `deliver_at <= now()` bằng `FOR UPDATE SKIP LOCKED`, đổi sang `delivered`.
- **Hết hạn:** thread pending quá 7 ngày chưa phản hồi thì `declined`. Thread active không có thư mới trong 30 ngày thì `closed`.
- **Giới hạn & Mở rộng đồng thuận:** tổng số thư tối đa `max_letters` (mặc định 6). Thư cuối giao xong thì thread tự `closed` (`closed_by IS NULL`). Khi cả hai bên cùng gọi `POST /threads/{id}/extend` (lúc `active` hoặc vừa hoàn tất tự nhiên), `max_letters` tăng thêm `+6` (tối đa `18`) và thread tự mở lại `active` nếu vừa hoàn tất tự nhiên.

## 8b. Nghi thức hằng đêm: Câu hỏi đêm nay, Chai thư mỗi ngày & Thư gửi tương lai (`005`)
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `GET /prompts/tonight` | M | — | `{night_date, prompt_key, question, subtext}` | — |
| `GET /bottles/today` | M✓ | — | `{night_date, picked_today, item?}` | — |
| `POST /bottles/pick` | M✓ | — | `{status: picked \| already_picked \| empty_sea, night_date, item?}` | — |
| `POST /capsules` | M✓ | `{content, delay_days?, title?}` | 201 `{id, delay_days, created_at, deliver_at, is_ready, content: null}` | 400 VALIDATION_ERROR, 429 RATE_LIMITED |
| `GET /capsules` | M✓ | — | `{items: [...]}` | — |
| `GET /capsules/{id}` | M✓ Owner | — | Chi tiết thư (`content` = `null` nếu chưa tới `deliver_at`) | 404 NOT_FOUND |
| `DELETE /capsules/{id}` | M✓ Owner | — | 204 | 404 NOT_FOUND |

## 8c. Bưu Điện Đêm: Khóa mềm, Vé Đêm, Thư Thất Lạc & 3 Cánh Cửa (`006`)
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `GET /night/status` | M | — | Trạng thái khóa mềm (`22:00–05:00` VN), ô cửa sổ sáng đèn ẩn danh, tâm trạng đêm | — |
| `POST /night/checkin` | M | `{mood}` | 200 `NightStatusResponse` | 400 VALIDATION_ERROR |
| `POST /night/glow` | M✓ | — | 200 `{sent, message}` (gửi 1 tia ấm ẩn danh) | 429 RATE_LIMITED |
| `GET /night/ticket` | M | — | Vé Đêm không PII / không nội dung riêng tư để render PNG cục bộ | — |
| `GET /unsent/today` | M | — | Danh sách thư thất lạc đã nhận đọc hộ trong đêm | — |
| `POST /unsent/pick` | M✓ | `{recipient_tag?}` | 200 `{status, remaining_today, post?}` (tối đa 3/đêm, cấp Quy tắc 3) | — |
| `GET /doors` | M | — | Danh sách phiên `3 Cánh Cửa` của user & `waiting_moods` ẩn danh | — |
| `POST /doors/enter` | M✓ | `{mood_tag, round_1_answer}` | 201 `{outcome: matched \| waiting_match \| crisis, session?, support?}` | 400 VALIDATION_ERROR, 409 THREAD_LIMIT_REACHED, 429 RATE_LIMITED |
| `GET /doors/{id}` | M thành viên | — | Chi tiết 3 vòng (`partner_answer = null` cho tới khi cả 2 cùng nộp) | 404 NOT_FOUND |
| `POST /doors/{id}/answers` | M✓ thành viên | `{round_no: 2 \| 3, content}` | 201 `{outcome, session?, support?}` (lọc luật cứng tức thì) | 400 VALIDATION_ERROR, 403 ACTION_NOT_ALLOWED, 409 MESSAGE_IN_FLIGHT |
| `POST /doors/{id}/continue` | M✓ thành viên | — | 200 `{status, converted, converted_thread_id?}` (đồng thuận chuyển sang thread) | 403 ACTION_NOT_ALLOWED, 409 THREAD_NOT_OPEN |
| `POST /doors/{id}/close` | M thành viên | — | 204 | 404 NOT_FOUND |
| `POST /doors/{id}/block` | M thành viên | — | 204 (chặn hai chiều, đóng thread & phiên cửa mở) | 404 NOT_FOUND |
| `POST /doors/{id}/report` | M thành viên | `{reason, detail?}` | 201 `{id}` (tạo report + moderation_case và khép phiên) | 404 NOT_FOUND, 429 RATE_LIMITED |

## 9. Báo cáo (/reports)
| Endpoint | Quyền | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- | --- |
| `POST /reports` | M | `{target_type, target_id, reason, detail?}` | 201 `{id}` | 404 NOT_FOUND, 429 RATE_LIMITED |
| `GET /reports/mine` | M | — | `{items: [{id, status, created_at}]}` | — |

- Chỉ báo cáo được nội dung bạn thật sự thấy. Mỗi báo cáo tự tạo `moderation_case`.

## 10. Kiểm duyệt (/moderation) — quyền Mod
| Endpoint | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- |
| `GET /moderation/cases` | `?status=open&priority=&limit&cursor` | `{items: [...]}` | — |
| `GET /moderation/cases/{id}` | — | `{case, target, ai, reports, author_ref}` | 404 NOT_FOUND |
| `POST /moderation/cases/{id}/claim` | — | 200 `{assigned_to: me}` | 409 CASE_ALREADY_CLAIMED |
| `POST /moderation/cases/{id}/resolve` | `{resolution, note, sanction?}` | 200 | 409 CASE_ALREADY_RESOLVED, 403 CONFLICT_OF_INTEREST |
| `POST /moderation/cases/{id}/escalate` | `{note}` | 200 `{status: escalated}` | 409 CASE_ALREADY_RESOLVED |

- Xem chi tiết case ghi `audit_logs` với action `mod.view_content`, cùng transaction với việc trả nội dung.
- Moderator không nhận email hay nickname; `author_ref` là mã nội bộ để thấy lịch sử vi phạm.

## 11. Quản trị (/admin) — quyền Admin
Mọi endpoint yêu cầu MFA step-up trong 15 phút gần nhất, thiếu thì trả `403 MFA_REQUIRED`.

| Endpoint | Request | Phản hồi | Lỗi chính |
| --- | --- | --- | --- |
| `GET /admin/users` | `?status=&role=&email=` | `{items: [...]}` | — |
| `GET /admin/users/{id}` | — | Tài khoản kèm lịch sử `user_sanctions` | 404 NOT_FOUND |
| `POST /admin/users/{id}/suspend` | `{reason, ends_at}` | 200 | 404 NOT_FOUND |
| `POST /admin/users/{id}/unsuspend` | `{reason}` | 200 | 404 NOT_FOUND |
| `POST /admin/users/{id}/ban` | `{reason}` | 200 | 404 NOT_FOUND |
| `PATCH /admin/users/{id}/role` | `{role}` | 200 | 409 LAST_ADMIN, 403 FORBIDDEN |
| `GET /admin/audit-logs` | `?actor_id=&action=&from=&to=&cursor` | `{items: [...]}` | — |
| `GET /admin/metrics` | `?from=&to=` | `{posts_created, similar_shown, ...}` | — |

## 12. Mã lỗi
`VALIDATION_ERROR`, `AGE_NOT_CONFIRMED`, `TOKEN_INVALID_OR_EXPIRED`, `UNAUTHENTICATED`, `INVALID_CREDENTIALS`, `FORBIDDEN`, `ACCOUNT_RESTRICTED`, `EMAIL_NOT_VERIFIED`, `MFA_REQUIRED`, `ACTION_NOT_ALLOWED`, `CANNOT_REPLY_OWN_POST`, `CANNOT_RESONATE_OWN_POST`, `CONFLICT_OF_INTEREST`, `NOT_FOUND`, `EMAIL_TAKEN`, `NICKNAME_TAKEN`, `POST_NOT_PUBLISHED`, `POST_ALREADY_REMOVED`, `ALREADY_RESONATED`, `THREAD_EXISTS`, `THREAD_NOT_PENDING`, `FIRST_LETTER_NOT_DELIVERED`, `THREAD_NOT_OPEN`, `MESSAGE_IN_FLIGHT`, `THREAD_LIMIT_REACHED`, `CASE_ALREADY_CLAIMED`, `CASE_ALREADY_RESOLVED`, `LAST_ADMIN`, `RATE_LIMITED`, `INTERNAL_ERROR`.

## 13. Giới hạn tần suất (Rate Limits)
- Đăng nhập: 5 lần / 15 phút / (IP + email)
- Đăng ký: 5 / giờ / IP
- Thử mã mời sai (khi `INVITE_ONLY=true`): 5 / giờ / IP
- Quên mật khẩu: 3 / giờ / email
- Đăng bài: 10 / ngày / tài khoản
- Tạo thread mới: 5 / ngày / tài khoản
- Gửi thư: 20 / ngày / tài khoản
- Resonance: 100 / ngày / tài khoản
- Báo cáo: 20 / ngày / tài khoản
- Thư gửi tương lai (`POST /capsules`): 10 / ngày / tài khoản
- Các endpoint còn lại: 120 request / phút / phiên

## 14. Bộ test bắt buộc (Backend API)
- Bài ẩn danh: mọi response gửi cho người khác không chứa user_id hay nickname.
- IDOR: đổi id bài, thread, thư, case giữa hai tài khoản đều ra 404. Bài pending, in_review, crisis, removed của người khác ra 404.
- Thư chưa tới deliver_at không xuất hiện phía người nhận.
- Chặn giữa chừng: thư scheduled thành cancelled, thread blocked, gửi tiếp ra 403 ACTION_NOT_ALLOWED.
- Hai thư liên tiếp của cùng một người khi thư trước chưa giao: 409 MESSAGE_IN_FLIGHT.
- Idempotency-Key: gửi lặp không tạo bản ghi trùng.
- Vượt rate limit: 429 kèm Retry-After.
