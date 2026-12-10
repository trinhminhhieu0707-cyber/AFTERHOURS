"""Development-only script to seed synthetic stories + embeddings for manual /similar testing.

WARNING:
- Loads SYNTHETIC seed data from `backend/app/ai/similarity/similarity_corpus_seed.jsonl`
  (dữ liệu tổng hợp, KHÔNG phải câu chuyện người dùng thật).
- Refuses to run when APP_ENV=production.
- Idempotent: re-running skips stories already inserted by synthetic seed accounts.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.ai.similarity.embedding_providers import EmbeddingProvider
from app.config import PROJECT_ROOT, get_settings
from app.core.embedding_service import EmbeddingService, build_embedding_provider
from app.core.security import hash_password
from app.db.pool import Database

DEFAULT_CORPUS_PATH = PROJECT_ROOT / "backend" / "app" / "ai" / "similarity" / "similarity_corpus_seed.jsonl"
SYNTHETIC_SEED_USERS = [
    ("seed_story_1@afterhours.example", "seed_story_1"),
    ("seed_story_2@afterhours.example", "seed_story_2"),
    ("seed_story_3@afterhours.example", "seed_story_3"),
    ("seed_story_4@afterhours.example", "seed_story_4"),
    ("seed_story_5@afterhours.example", "seed_story_5"),
]


def seed_synthetic_stories(
    database_url: str,
    *,
    app_env: str = "development",
    corpus_path: Path = DEFAULT_CORPUS_PATH,
    embedding_provider_spec: str = "hashing",
    embedding_dim: int = 1024,
    provider: EmbeddingProvider | None = None,
) -> dict[str, int]:
    """Seed synthetic stories from similarity_corpus_seed.jsonl and embed them."""
    if app_env == "production":
        raise RuntimeError("Refusing to seed synthetic stories in production environment.")

    docs = [
        json.loads(line)
        for line in corpus_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    resolved_provider = provider or build_embedding_provider(embedding_provider_spec, dim=embedding_dim)
    emb_service = EmbeddingService(provider=resolved_provider, dim=embedding_dim)

    user_ids: list[UUID] = []
    created_posts: list[UUID] = []
    skipped_posts = 0

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            # Map topic slug -> id from seeded topics table.
            cur.execute("SELECT id, slug FROM topics")
            topic_map = {r["slug"]: int(r["id"]) for r in cur.fetchall()}

            pw_hash = hash_password("DevSeedOnlyPassword123!")
            for email, nickname in SYNTHETIC_SEED_USERS:
                cur.execute("SELECT id FROM users WHERE email = %(e)s", {"e": email})
                existing = cur.fetchone()
                if existing is not None:
                    user_ids.append(existing["id"])
                    continue
                cur.execute(
                    """
                    INSERT INTO users (
                        email, password_hash, role, status,
                        confirmed_18_at, terms_version, terms_accepted_at, email_verified_at
                    )
                    VALUES (%(e)s, %(pw)s, 'member', 'active', now(), 'v1-dev-seed', now(), now())
                    RETURNING id
                    """,
                    {"e": email, "pw": pw_hash},
                )
                uid = cur.fetchone()["id"]
                cur.execute(
                    "INSERT INTO profiles (user_id, nickname) VALUES (%(uid)s, %(nick)s)",
                    {"uid": uid, "nick": nickname},
                )
                user_ids.append(uid)

            for idx, doc in enumerate(docs):
                uid = user_ids[idx % len(user_ids)]
                content = doc["text"]
                topic_id = topic_map.get(doc.get("topic")) or topic_map.get("other")
                cur.execute(
                    "SELECT id FROM posts WHERE user_id = %(uid)s AND content = %(c)s LIMIT 1",
                    {"uid": uid, "c": content},
                )
                if cur.fetchone() is not None:
                    skipped_posts += 1
                    continue
                cur.execute(
                    """
                    INSERT INTO posts (user_id, type, content, topic_id, is_anonymous, status, published_at)
                    VALUES (%(uid)s, 'story', %(content)s, %(tid)s, true, 'published', now())
                    RETURNING id
                    """,
                    {"uid": uid, "content": content, "tid": topic_id},
                )
                created_posts.append(cur.fetchone()["id"])
        conn.commit()

    db = Database(database_url, min_size=1, max_size=2)
    db.open()
    embedded_count = 0
    try:
        for pid in created_posts:
            if emb_service.embed_post(db, pid):
                embedded_count += 1
    finally:
        db.close()

    return {
        "users": len(user_ids),
        "created_posts": len(created_posts),
        "skipped_posts": skipped_posts,
        "embedded_posts": embedded_count,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Seed SYNTHETIC stories + embeddings from similarity_corpus_seed.jsonl (dev only)."
    )
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    settings = get_settings()
    summary = seed_synthetic_stories(
        args.database_url or settings.database_url,
        app_env=settings.app_env,
        embedding_provider_spec=settings.embedding_provider,
        embedding_dim=settings.embedding_dim,
    )
    print(
        "[SYNTHETIC DEV DATA — dữ liệu tổng hợp, KHÔNG dùng cho production] "
        f"users={summary['users']} created_posts={summary['created_posts']} "
        f"skipped_posts={summary['skipped_posts']} embedded_posts={summary['embedded_posts']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

