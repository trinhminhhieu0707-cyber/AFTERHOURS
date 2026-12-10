# AFTERHOURS — Đặc tả Embedding và Parallel Stories
Tài liệu này đi cùng 5 file trong thư mục `backend/app/ai/similarity/`: `embedding_providers.py`, `similar_stories.py`, `eval_similarity.py`, `test_similar_stories.py`, `similarity_corpus_seed.jsonl`. Bám theo `001_init.sql` và đặc tả API v1 (GET `/posts/{id}/similar`).

## 1. Nguyên tắc
- Gợi ý câu chuyện, không gợi ý người. Hệ thống không suy đoán hoàn cảnh hay tâm lý của ai. Nó chỉ nối các bài có nội dung gần nhau.
- Chỉ bài `published` mới có embedding. Bài `pending`, `in_review`, `crisis`, `rejected`, `removed` không bao giờ được embed. Thư trong thread (`letter_messages`) và nội dung riêng tư không bao giờ vào kho vector.
- Gợi ý không ép. Không đủ giống thì trả `no_match_yet`, không lấp cho đủ 3 bài.

## 2. Dữ liệu được embed
- Văn bản là `content` đã chuẩn hóa bằng `prepare_text` (gộp khoảng trắng, cắt tối đa 2000 ký tự).
- Embed chạy trong job nền `embed_post` sau khi bài được `published`.
- Xóa bài thì embedding bị xóa theo (`ON DELETE CASCADE`).
- Họ model e5 cần tiền tố `query:` cho cả hai phía; `SentenceTransformersProvider` tự làm việc này.

## 3. Chọn model
| Ứng viên | Số chiều | Ghi chú |
| --- | --- | --- |
| `tfidf` | tùy corpus | Baseline từ khóa, không ML |
| `paraphrase-multilingual-MiniLM-L12-v2` | 384 | Nhỏ, nhanh |
| `intfloat/multilingual-e5-base` | 768 | Cân bằng giữa tốc độ và chất lượng |
| `intfloat/multilingual-e5-large` | 1024 | Nặng hơn, chất lượng tốt |
| `BAAI/bge-m3` | 1024 | Đa ngôn ngữ, ngữ cảnh dài |

Cột `post_embeddings.embedding` hiện là `vector(1024)`. Biến môi trường `EMBEDDING_DIM` phải khớp.

## 4. Lưu trữ và truy vấn
- Vector được chuẩn hóa L2, dùng cosine (`<=>` trong pgvector), chỉ mục HNSW.
- Truy vấn `SIMILAR_SQL` lọc: không phải bài của chính mình, bài published, tài khoản active, không bị chặn hai chiều, chưa được gợi ý trước đó, và bài chưa vượt `exposure_cap` trong 7 ngày.
- Sau khi lấy 15 ứng viên, MMR (`mmr_select`) chọn tối đa 3 bài vừa giống vừa khác nhau.
- Kết quả được chốt 24 giờ trong `similar_impressions`.

## 5. Đánh giá & Baseline
Chạy trên corpus seed 40 bài:
- `Chọn bừa`: P@3 = 7.7%
- `tfidf` (từ khóa): P@3 = 33.3%, P@3 MMR (lam 0.7) = 29.2%, Topic P = 46.7%, Hard negative = 13.3%, MRR = 0.588

Baseline từ khóa hơn chọn bừa nhưng vẫn rất yếu. Embedding ngữ nghĩa sẽ chứng minh giá trị vượt trội.
