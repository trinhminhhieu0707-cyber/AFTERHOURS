"""Periodic cleanup service for expired idempotency keys, rate limits, sessions, and done jobs."""
from __future__ import annotations

from datetime import timedelta

from app.core.clock import Clock, SystemClock
from app.db.pool import Database


def cleanup_expired_data(
    db: Database,
    *,
    clock: Clock | None = None,
    idempotency_ttl_hours: int = 24,
    rate_limit_retention_days: int = 2,
    revoked_session_retention_days: int = 7,
    done_jobs_ttl_days: int = 7,
) -> dict[str, int]:
    """Idempotently purge expired ephemeral records using an injectable clock."""
    clk = clock or SystemClock()
    now = clk.now()
    idem_cutoff = now - timedelta(hours=idempotency_ttl_hours)
    rl_cutoff = now - timedelta(days=rate_limit_retention_days)
    revoked_cutoff = now - timedelta(days=revoked_session_retention_days)
    jobs_cutoff = now - timedelta(days=done_jobs_ttl_days)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM idempotency_keys WHERE created_at <= %(cutoff)s",
                {"cutoff": idem_cutoff},
            )
            deleted_idem = cur.rowcount

            cur.execute(
                "DELETE FROM rate_limits WHERE window_start <= %(cutoff)s",
                {"cutoff": rl_cutoff},
            )
            deleted_rl = cur.rowcount

            cur.execute(
                """
                DELETE FROM sessions
                WHERE expires_at <= %(now)s
                   OR (revoked_at IS NOT NULL AND revoked_at <= %(revoked_cutoff)s)
                """,
                {"now": now, "revoked_cutoff": revoked_cutoff},
            )
            deleted_sessions = cur.rowcount

            cur.execute(
                """
                DELETE FROM jobs
                WHERE status = 'done' AND finished_at IS NOT NULL AND finished_at <= %(cutoff)s
                """,
                {"cutoff": jobs_cutoff},
            )
            deleted_jobs = cur.rowcount
        conn.commit()

    return {
        "idempotency_keys": deleted_idem,
        "rate_limits": deleted_rl,
        "sessions": deleted_sessions,
        "done_jobs": deleted_jobs,
    }

