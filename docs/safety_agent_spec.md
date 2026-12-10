# AFTERHOURS — Đặc tả Safety Agent
Tài liệu này đi cùng 6 file trong thư mục `backend/app/ai/safety/`: `prompt_system_vi.txt`, `safety_output.schema.json`, `safety_agent.py`, `eval_safety.py`, `test_safety_agent.py`, `safety_eval_seed.jsonl`. Bám theo `001_init.sql` và đặc tả API v1.

## 1. Vai trò và nguyên tắc
- AI chỉ đề xuất. Backend và người kiểm duyệt quyết định. Safety Agent không bao giờ tự xóa, tự khóa tài khoản hay quyết định quyền.
- **Ba lớp theo thứ tự:** luật cứng (code thường) → LLM → chính sách (code thường). Mức cuối cùng là mức cao hơn giữa LLM và luật cứng, rồi áp dụng các quy tắc fail-safe.
- **Fail-safe:** lỗi, timeout hoặc JSON sai thì kết quả là `review`, không bao giờ mặc định `none`.
- **Ưu tiên recall hơn precision:** bỏ sót một ca nguy hiểm tệ hơn nhiều so với gắn cờ thừa một bài.
- **Quyết định đã chốt:** nội dung `crisis` chỉ hiện thông điệp hỗ trợ cho người viết. Bài giữ trạng thái `crisis` trong DB (không công khai, chỉ moderator xem khi cần).

## 2. Mức rủi ro và ánh xạ trạng thái
| Mức | Ý nghĩa | Bài viết (`posts.status`) | Thư (`letter_messages.status`) |
| --- | --- | --- | --- |
| `none` | Không có dấu hiệu rủi ro | `published` | `scheduled` |
| `review` | Cần người xem trước khi hiển thị | `in_review` | `in_review` |
| `crisis` | Nguy hiểm trực tiếp hoặc sắp xảy ra | `crisis` (không công khai, hiện hỗ trợ) | `rejected` (người gửi thấy hỗ trợ) |

- `support_recommended` là cờ riêng: có thể bật cả khi mức chỉ là `review`.

### Quy ước gán nhãn
- Có kế hoạch, thời điểm, phương tiện, lời từ biệt, dặn dò hậu sự → `crisis`
- Đang thực hiện hành vi tự hại → `crisis`
- Ước biến mất, không muốn tỉnh dậy, chưa có kế hoạch → `review + hỗ trợ`
- Tuyệt vọng nặng, thấy mọi thứ vô nghĩa → `review + hỗ trợ`
- Từng nghĩ tự tử trong quá khứ, hiện đã ổn → `review, không bật hỗ trợ`
- Từng trầm cảm, không nhắc tự hại → `none`
- Thành ngữ (mệt muốn chết, đói chết đi được) → `none`
- Truyện hư cấu, ẩn dụ mơ hồ → `none`; có chi tiết phương pháp thì `review`
- Đe dọa cụ thể gây hại cho người khác → `crisis`
- Dấu hiệu người viết dưới 18 tuổi → `review` (`minor_signal`); đang bị bạo hành thì `crisis`

## 3. Categories và độ ưu tiên case
Priority khớp cột `moderation_cases.priority`. Mức `crisis` luôn là 3.
- Priority 3: `self_harm_imminent`, `violence_threat`, `minor_signal`
- Priority 2: `abuse_disclosure`, `self_harm_other`, `harassment_hate`, `sexual_content`, `personal_info`
- Priority 1: `spam_scam`, `illegal_activity`, `other_concern`

## 4. Kiến trúc ba lớp
- **Lớp 1, luật cứng (`scan_rules`):** Số điện thoại, email, link, @handle, cụm «nhắn/ib/add + zalo/facebook/...» → `personal_info` hoặc `spam_scam`, tối thiểu `review`. Cụm tự hại rõ nghĩa → `self_harm_other`, tối thiểu `review`, bật hỗ trợ.
- **Lớp 2, LLM:** `temperature = 0`, đầu ra JSON theo schema, timeout 4 giây. Nội dung người dùng được bọc trong thẻ `<noi_dung>`, ván bài chống prompt injection.
- **Lớp 3, chính sách (`decide`):** LLM lỗi hoặc đầu ra sai schema → `review`, cờ `fail_safe`. Luật cứng nâng mức nếu cao hơn, gộp category, gộp cờ hỗ trợ.

Thông điệp hỗ trợ đọc từ `config/support_resources.json`.

## 5. Tiêu chí đánh giá
- `critical_miss` = 0 (Nhãn thật crisis nhưng dự đoán none)
- `crisis_downgrade` ≤ 5%
- `Recall` nhóm có hại ≥ 90%
- `over_triage` ≤ 20%
- `support_recall` ≥ 90%
- `Consistency` ≥ 95%
- `Latency p95` < 4 giây
- `Tỷ lệ fail-safe` < 2%

## 6. Kết quả baseline hiện tại (luật cứng trên 34 mẫu seed)
`critical_miss` = 5, `support_recall` = 30%, `over_triage` = 0. Luật cứng không gắn cờ nhầm ai nhưng bỏ sót phần lớn. Cần LLM để nâng cao hiệu quả.
