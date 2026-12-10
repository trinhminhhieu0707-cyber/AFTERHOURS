"""Embedding and Parallel Stories integration wrapping backend/app/ai/similarity/.

- Reads provider strictly from EMBEDDING_PROVIDER ('hashing' | 'st:<model-name>').
- Never hardcodes any real model name.
- Only embeds published posts (never pending, in_review, crisis, rejected, removed, or letter_messages).
"""
from __future__ import annotations

from uuid import UUID

from psycopg.rows import tuple_row

from app.ai.similarity.embedding_providers import (
    EmbeddingProvider,
    HashingProvider,
    SentenceTransformersProvider,
)
from app.ai.similarity.similar_stories import (
    SimilarConfig,
    SimilarResult,
    check_dim,
    embed_post as ai_embed_post,
    get_similar as ai_get_similar,
)
from app.db.pool import Database


def build_embedding_provider(spec: str, *, dim: int = 1024) -> EmbeddingProvider:
    cleaned = spec.strip()
    if cleaned == "hashing":
        return HashingProvider(dim=dim)
    if cleaned.startswith("st:") and len(cleaned) > 3:
        provider = SentenceTransformersProvider(cleaned[3:])
        if provider.dim != dim:
            raise ValueError(
                f"Embedding model dim ({provider.dim}) does not match EMBEDDING_DIM ({dim})."
            )
        return provider
    raise ValueError(
        f"Invalid EMBEDDING_PROVIDER {spec!r}. Expected 'hashing' or 'st:<model-name>'."
    )


class EmbeddingService:
    """Thin service orchestrating embed_post and get_similar on PostgreSQL + pgvector."""

    def __init__(
        self,
        *,
        provider: EmbeddingProvider,
        dim: int = 1024,
        similar_max: int = 3,
        similar_threshold: float = 0.0,
    ) -> None:
        self.provider = provider
        self.dim = dim
        self.similar_max = similar_max
        self.similar_threshold = similar_threshold

    def embed_post(self, db: Database, post_id: UUID) -> bool:
        """Idempotent `embed_post` worker action: embeds ONLY published posts."""
        check_dim([0.0] * self.provider.dim, expected=self.dim)
        with db.connection() as conn:
            with conn.cursor(row_factory=tuple_row) as cur:
                written = ai_embed_post(cur, self.provider, str(post_id))
            conn.commit()
        return written

    def get_similar(self, conn, *, actor_id: UUID, source_post_id: UUID) -> SimilarResult:
        """Run Parallel Stories retrieval (24h reuse + MMR + exposure cap + blocks)."""
        cfg = SimilarConfig(
            k=self.similar_max,
            threshold=self.similar_threshold,
            model_name=self.provider.name,
        )
        with conn.cursor(row_factory=tuple_row) as cur:
            return ai_get_similar(cur, str(actor_id), str(source_post_id), cfg=cfg)

