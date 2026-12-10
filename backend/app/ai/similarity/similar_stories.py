"""Parallel Stories: lưu embedding, tìm câu chuyện tương đồng, chọn kết quả đa dạng.

Phần thuần Python (mmr_select, select_results, to_pgvector, check_dim, prepare_text) đã có test.
Phần chạm DB (SQL, get_similar, embed_post) viết theo schema nhưng CHƯA chạy thử trên Postgres thật.
Con trỏ `cur` là DB-API cursor (psycopg 3, tham số dạng %(name)s).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .embedding_providers import EmbeddingProvider, prepare_text

# Phải khớp số chiều của cột post_embeddings.embedding (schema đặt tạm 1024).
EMBEDDING_DIM = int(os.environ.get("EMBEDDING_DIM", "1024"))


@dataclass(frozen=True)
class SimilarConfig:
    k: int = 3                  # số bài trả về tối đa (SIMILAR_MAX)
    candidate_k: int = 15       # số ứng viên lấy từ DB trước khi chọn đa dạng
    threshold: float = float(os.environ.get("SIMILAR_THRESHOLD", "0.0"))  # PHẢI hiệu chỉnh bằng eval_similarity.py
    lam: float = 0.7            # MMR: 1.0 = chỉ theo độ giống, nhỏ hơn = đa dạng hơn
    exposure_cap: int = 20      # một bài không bị gợi ý quá số lần này trong 7 ngày (chống "bài hút")
    reuse_hours: int = 24       # kết quả được chốt trong khoảng này
    model_name: str = os.environ.get("EMBEDDING_MODEL", "unset")


# --------------------------------------------------------------------------
# Hàm thuần
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Candidate:
    post_id: str
    score: float                              # cosine similarity với bài nguồn
    vector: Optional[Sequence[float]] = None  # vector đã chuẩn hóa; None thì bỏ qua bước đa dạng hóa


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def mmr_select(cands: Sequence[Candidate], k: int = 3, lam: float = 0.7, threshold: float = 0.0) -> list[Candidate]:
    """Chọn k bài: vừa giống bài nguồn, vừa khác nhau. Lọc theo ngưỡng trước, không ép đủ k."""
    pool = sorted((c for c in cands if c.score >= threshold), key=lambda c: -c.score)
    if not pool or k <= 0:
        return []
    chosen = [pool[0]]
    rest = pool[1:]
    while rest and len(chosen) < k:
        def mmr(c: Candidate) -> float:
            if c.vector is None:
                return c.score
            sims = [dot(c.vector, s.vector) for s in chosen if s.vector is not None]
            return lam * c.score - (1 - lam) * (max(sims) if sims else 0.0)

        best = max(rest, key=mmr)
        chosen.append(best)
        rest.remove(best)
    return chosen


def to_pgvector(vec: Sequence[float]) -> str:
    """Dạng chuỗi pgvector '[0.1,0.2,...]' dùng khi chưa cài adapter."""
    return "[" + ",".join(f"{x:.7g}" for x in vec) + "]"


def check_dim(vec: Sequence[float], expected: int = EMBEDDING_DIM) -> None:
    if len(vec) != expected:
        raise ValueError(
            f"embedding có {len(vec)} chiều nhưng cột post_embeddings.embedding là vector({expected}). "
            "Đổi model thì cần migration đổi số chiều và embed lại toàn bộ bài."
        )


# --------------------------------------------------------------------------
# SQL
# --------------------------------------------------------------------------
UPSERT_EMBEDDING_SQL = """
INSERT INTO post_embeddings (post_id, model_name, embedding)
VALUES (%(post_id)s, %(model_name)s, %(embedding)s::vector)
ON CONFLICT (post_id) DO UPDATE
SET model_name = EXCLUDED.model_name, embedding = EXCLUDED.embedding, created_at = now()
"""

# Bộ lọc dùng chung cho truy vấn mới và truy vấn tái sử dụng kết quả 24 giờ.
# Alias: p = posts, u = users. :me = người xem.
ELIGIBLE = """
  p.status = 'published'
  AND p.user_id <> %(me)s
  AND p.id <> %(source_post_id)s
  AND u.status = 'active'
  AND NOT EXISTS (SELECT 1 FROM blocked_pairs b WHERE b.user_a = %(me)s AND b.user_b = p.user_id)
"""

SIMILAR_SQL = f"""
WITH q AS (SELECT embedding FROM post_embeddings WHERE post_id = %(source_post_id)s)
SELECT p.id, 1 - (e.embedding <=> q.embedding) AS score, e.embedding
FROM q, post_embeddings e
JOIN posts p ON p.id = e.post_id
JOIN users u ON u.id = p.user_id
WHERE {ELIGIBLE}
  -- novelty: không gợi ý lại bài người này đã được xem ở lần khác
  AND NOT EXISTS (SELECT 1 FROM similar_impressions i
                  WHERE i.user_id = %(me)s AND i.recommended_post_id = p.id)
  -- chống "bài hút": bài đã bị gợi ý quá nhiều trong 7 ngày thì tạm nghỉ
  AND (SELECT count(*) FROM similar_impressions i2
       WHERE i2.recommended_post_id = p.id AND i2.created_at > now() - interval '7 days') < %(exposure_cap)s
ORDER BY e.embedding <=> q.embedding
LIMIT %(candidate_k)s
"""
# Lưu ý quy mô: với vài chục nghìn bài trở lên, lấy vector nguồn ở ứng dụng rồi truyền như tham số hằng
# để HNSW được dùng; tăng hnsw.ef_search hoặc bật iterative scan (pgvector >= 0.8) vì bộ lọc làm ít kết quả.

REUSE_SQL = f"""
SELECT i.id, i.recommended_post_id, i.rank
FROM similar_impressions i
JOIN posts p ON p.id = i.recommended_post_id
JOIN users u ON u.id = p.user_id
WHERE i.user_id = %(me)s AND i.source_post_id = %(source_post_id)s
  AND i.created_at > now() - make_interval(hours => %(reuse_hours)s)
  AND {ELIGIBLE}
ORDER BY i.rank
"""

INSERT_IMPRESSION_SQL = """
INSERT INTO similar_impressions (user_id, source_post_id, recommended_post_id, rank, score, model_name)
VALUES (%(me)s, %(source_post_id)s, %(recommended_post_id)s, %(rank)s, %(score)s, %(model_name)s)
RETURNING id
"""


@dataclass
class SimilarItem:
    impression_id: str
    post_id: str
    rank: int


@dataclass
class SimilarResult:
    status: str                       # ready | no_match_yet | pending_embedding
    items: list[SimilarItem] = field(default_factory=list)


def get_similar(cur, me: str, source_post_id: str, cfg: SimilarConfig = SimilarConfig()) -> SimilarResult:
    """GET /posts/{id}/similar. Quyền sở hữu bài nguồn và trạng thái published do tầng API kiểm tra trước."""
    params = {"me": me, "source_post_id": source_post_id, "reuse_hours": cfg.reuse_hours,
              "exposure_cap": cfg.exposure_cap, "candidate_k": cfg.candidate_k}

    cur.execute(REUSE_SQL, params)
    reused = cur.fetchall()
    if reused:
        return SimilarResult("ready", [SimilarItem(str(r[0]), str(r[1]), int(r[2])) for r in reused])

    cur.execute("SELECT 1 FROM post_embeddings WHERE post_id = %(source_post_id)s", params)
    if cur.fetchone() is None:
        return SimilarResult("pending_embedding")

    cur.execute(SIMILAR_SQL, params)
    cands = [Candidate(str(r[0]), float(r[1]), list(r[2])) for r in cur.fetchall()]
    chosen = mmr_select(cands, k=cfg.k, lam=cfg.lam, threshold=cfg.threshold)

    items = []
    for rank, c in enumerate(chosen, 1):
        cur.execute(INSERT_IMPRESSION_SQL, {**params, "recommended_post_id": c.post_id, "rank": rank,
                                            "score": c.score, "model_name": cfg.model_name})
        items.append(SimilarItem(str(cur.fetchone()[0]), c.post_id, rank))
    return SimilarResult("ready" if items else "no_match_yet", items)


def embed_post(cur, provider: EmbeddingProvider, post_id: str) -> bool:
    """Job nền 'embed_post': idempotent (idempotency_key = embed_post:<post_id>). True nếu đã ghi embedding."""
    cur.execute("SELECT content, status FROM posts WHERE id = %(id)s", {"id": post_id})
    row = cur.fetchone()
    if row is None or row[1] != "published":
        return False  # bài bị xóa/chưa duyệt: không embed (không bao giờ embed crisis/in_review)
    vec = provider.embed([prepare_text(row[0])])[0]
    check_dim(vec)
    cur.execute(UPSERT_EMBEDDING_SQL, {"post_id": post_id, "model_name": provider.name,
                                       "embedding": to_pgvector(vec)})
    return True
