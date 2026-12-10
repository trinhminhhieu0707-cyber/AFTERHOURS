"""Account deletion anonymization & 30-day content purge jobs.

Approved policy:
1. Immediately on DELETE /api/v1/auth/me (and idempotently via `anonymize_user` job):
   - Scrubs PII (email, password_hash, profile nickname/avatar/bio, user_mfa, auth_tokens,
     sessions, idempotency_keys).
   - Marks all user's posts `removed` and deletes their `post_embeddings`.
   - Closes all open (`pending`/`active`) threads involving the user and cancels undelivered letters.
2. After 30 days (`purge_deleted_content`, idempotent, injectable Clock):
   - Overwrites `posts.content` and `letter_messages.content` of deleted users with '[đã xóa]'.
   - EXCEPTION: content linked to an unresolved `moderation_cases` row, or resolved less than
     30 days ago, is preserved until 30 days after `moderation_cases.resolved_at`.
   - Preserves internal `users.id`, `users.status`, `users.invited_by_code_id` (non-PII trace link),
     `user_sanctions`, and `audit_logs`.
"""
from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from app.core.audit import write_audit_log
from app.core.clock import Clock, SystemClock
from app.core.jobs import JOB_ANONYMIZE_USER, enqueue_job
from app.db.pool import Database

_ANONYMIZED_EMAIL_SUFFIX = "@anonymized.invalid"
PURGED_CONTENT_PLACEHOLDER = "[đã xóa]"


def enqueue_anonymize_user_job(cur, user_id: UUID) -> UUID | None:
    return enqueue_job(
        cur,
        job_type=JOB_ANONYMIZE_USER,
        payload={"user_id": str(user_id)},
        idempotency_key=f"anonymize_user:{user_id}",
    )


def apply_immediate_account_deletion_effects(cur, user_id: UUID) -> None:
    """Apply immediate deletion effects inside DELETE /auth/me (idempotent).

    - Removes all user's posts and deletes their embeddings.
    - Cancels undelivered letters and closes all open threads involving the user.
    - Scrubs PII (email, password_hash, profile, MFA, tokens, sessions, idempotency keys).
    """
    tombstone_email = f"deleted+{user_id.hex}{_ANONYMIZED_EMAIL_SUFFIX}"
    tombstone_nick = f"deleted_{user_id.hex[:12]}"

    # 1. Remove all posts of this user and delete their embeddings.
    cur.execute(
        """
        DELETE FROM post_embeddings
        WHERE post_id IN (SELECT id FROM posts WHERE user_id = %(uid)s)
        """,
        {"uid": user_id},
    )
    cur.execute(
        """
        UPDATE posts
        SET status = 'removed',
            removed_at = COALESCE(removed_at, now()),
            is_anonymous = true
        WHERE user_id = %(uid)s
        """,
        {"uid": user_id},
    )

    # 2. Cancel undelivered letters and close all open threads involving this user.
    cur.execute(
        """
        UPDATE letter_messages
        SET status = 'cancelled'
        WHERE status IN ('pending', 'scheduled', 'in_review')
          AND thread_id IN (
              SELECT id FROM letter_threads
              WHERE status IN ('pending', 'active')
                AND (initiator_id = %(uid)s OR author_id = %(uid)s)
          )
        """,
        {"uid": user_id},
    )
    cur.execute(
        """
        UPDATE letter_threads
        SET status = 'closed',
            closed_at = COALESCE(closed_at, now()),
            closed_by = COALESCE(closed_by, %(uid)s)
        WHERE status IN ('pending', 'active')
          AND (initiator_id = %(uid)s OR author_id = %(uid)s)
        """,
        {"uid": user_id},
    )

    # 3. Scrub PII and auth material.
    cur.execute(
        """
        UPDATE users
        SET status = 'deleted',
            deleted_at = COALESCE(deleted_at, now()),
            email = %(email)s,
            password_hash = '!ANONYMIZED',
            mfa_enabled = false
        WHERE id = %(uid)s
        """,
        {"email": tombstone_email, "uid": user_id},
    )
    cur.execute(
        """
        UPDATE profiles
        SET nickname = %(nick)s,
            avatar_url = NULL,
            bio = NULL
        WHERE user_id = %(uid)s
        """,
        {"nick": tombstone_nick, "uid": user_id},
    )
    cur.execute("DELETE FROM user_mfa WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM auth_tokens WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM sessions WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM idempotency_keys WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM daily_bottles WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM unsent_pickups WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM night_checkins WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute("DELETE FROM time_capsules WHERE user_id = %(uid)s", {"uid": user_id})
    cur.execute(
        """
        UPDATE blind_door_answers
        SET content = %(placeholder)s, status = 'removed'
        WHERE user_id = %(uid)s AND content <> %(placeholder)s
        """,
        {"uid": user_id, "placeholder": PURGED_CONTENT_PLACEHOLDER},
    )
    cur.execute(
        """
        UPDATE blind_door_sessions
        SET status = 'closed', updated_at = now()
        WHERE status IN ('waiting_match', 'active', 'completed')
          AND (user_a = %(uid)s OR user_b = %(uid)s)
        """,
        {"uid": user_id},
    )


def anonymize_deleted_user(db: Database, user_id: UUID) -> bool:
    """Idempotent background job ensuring full PII scrub + audit log for a deleted user."""
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, status::text AS status
                FROM users
                WHERE id = %(uid)s
                FOR UPDATE
                """,
                {"uid": user_id},
            )
            row = cur.fetchone()
            if row is None or row["status"] != "deleted":
                return False

            cur.execute(
                """
                SELECT 1 FROM audit_logs
                WHERE action = 'system.anonymize_user' AND resource_id = %(uid)s
                LIMIT 1
                """,
                {"uid": user_id},
            )
            already_logged = cur.fetchone() is not None

            apply_immediate_account_deletion_effects(cur, user_id)

            if not already_logged:
                write_audit_log(
                    cur,
                    actor_id=None,
                    action="system.anonymize_user",
                    resource_type="user",
                    resource_id=user_id,
                    metadata={"source": "worker.anonymize_user"},
                )
        conn.commit()
    return not already_logged


def purge_deleted_content(
    db: Database,
    *,
    clock: Clock | None = None,
    retention_days: int = 30,
) -> dict[str, int]:
    """Overwrite posts & letter_messages content of deleted users with '[đã xóa]' after 30 days.

    Exception: preserves content linked to any moderation_case that is unresolved OR was
    resolved less than `retention_days` ago. Preserves users.id, status, user_sanctions, audit_logs.
    """
    clk = clock or SystemClock()
    now = clk.now()
    cutoff = now - timedelta(days=retention_days)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE posts p
                SET content = %(placeholder)s
                FROM users u
                WHERE p.user_id = u.id
                  AND u.status = 'deleted'
                  AND u.deleted_at <= %(cutoff)s
                  AND p.content <> %(placeholder)s
                  AND NOT EXISTS (
                      SELECT 1 FROM moderation_cases mc
                      WHERE mc.target_post_id = p.id
                        AND (
                            mc.status <> 'resolved'
                            OR mc.resolved_at > %(cutoff)s
                        )
                  )
                """,
                {"placeholder": PURGED_CONTENT_PLACEHOLDER, "cutoff": cutoff},
            )
            purged_posts = cur.rowcount

            cur.execute(
                """
                UPDATE letter_messages m
                SET content = %(placeholder)s
                FROM users u
                WHERE m.sender_id = u.id
                  AND u.status = 'deleted'
                  AND u.deleted_at <= %(cutoff)s
                  AND m.content <> %(placeholder)s
                  AND NOT EXISTS (
                      SELECT 1 FROM moderation_cases mc
                      WHERE mc.target_message_id = m.id
                        AND (
                            mc.status <> 'resolved'
                            OR mc.resolved_at > %(cutoff)s
                        )
                  )
                """,
                {"placeholder": PURGED_CONTENT_PLACEHOLDER, "cutoff": cutoff},
            )
            purged_messages = cur.rowcount

            if purged_posts > 0 or purged_messages > 0:
                write_audit_log(
                    cur,
                    actor_id=None,
                    action="system.purge_deleted_content",
                    resource_type="content",
                    metadata={
                        "posts_purged": purged_posts,
                        "messages_purged": purged_messages,
                        "retention_days": retention_days,
                    },
                )
        conn.commit()

    return {"posts_purged": purged_posts, "messages_purged": purged_messages}
