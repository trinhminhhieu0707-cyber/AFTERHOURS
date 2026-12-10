"""PostgreSQL-backed background job queue using `jobs` table + FOR UPDATE SKIP LOCKED."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence
from uuid import UUID

from psycopg.types.json import Jsonb

JOB_SAFETY_CHECK = "safety_check"
JOB_EMBED_POST = "embed_post"
JOB_DELIVER_LETTERS = "deliver_letters"
JOB_EXPIRE_THREADS = "expire_threads"
JOB_CLEANUP_EXPIRED = "cleanup_expired"
JOB_ANONYMIZE_USER = "anonymize_user"
JOB_PURGE_DELETED_CONTENT = "purge_deleted_content"


@dataclass(frozen=True)
class JobRecord:
    id: UUID
    type: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def enqueue_job(
    cur,
    *,
    job_type: str,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    run_at: datetime | None = None,
    max_attempts: int = 5,
) -> UUID | None:
    """Insert a queued job. Returns job id, or None if deduplicated by idempotency_key."""
    scheduled_at = run_at or datetime.now(timezone.utc)
    if idempotency_key is not None:
        cur.execute(
            """
            INSERT INTO jobs (type, payload, run_at, max_attempts, idempotency_key)
            VALUES (%(type)s, %(payload)s, %(run_at)s, %(max_attempts)s, %(idempotency_key)s)
            ON CONFLICT (idempotency_key) DO NOTHING
            RETURNING id
            """,
            {
                "type": job_type,
                "payload": Jsonb(payload),
                "run_at": scheduled_at,
                "max_attempts": max_attempts,
                "idempotency_key": idempotency_key,
            },
        )
    else:
        cur.execute(
            """
            INSERT INTO jobs (type, payload, run_at, max_attempts)
            VALUES (%(type)s, %(payload)s, %(run_at)s, %(max_attempts)s)
            RETURNING id
            """,
            {
                "type": job_type,
                "payload": Jsonb(payload),
                "run_at": scheduled_at,
                "max_attempts": max_attempts,
            },
        )
    row = cur.fetchone()
    return row["id"] if row is not None else None


def claim_next_job(
    cur,
    *,
    worker_id: str,
    job_types: Sequence[str] | None = None,
    idempotency_key: str | None = None,
) -> JobRecord | None:
    """Atomically claim one due job using SELECT ... FOR UPDATE SKIP LOCKED."""
    conditions = ["status = 'queued'", "run_at <= now()"]
    params: dict[str, Any] = {}
    if job_types:
        conditions.append("type = ANY(%(job_types)s)")
        params["job_types"] = list(job_types)
    if idempotency_key is not None:
        conditions.append("idempotency_key = %(idempotency_key)s")
        params["idempotency_key"] = idempotency_key

    cur.execute(
        f"""
        SELECT id, type, payload, attempts, max_attempts
        FROM jobs
        WHERE {' AND '.join(conditions)}
        ORDER BY run_at ASC, created_at ASC
        FOR UPDATE SKIP LOCKED
        LIMIT 1
        """,
        params,
    )
    row = cur.fetchone()
    if row is None:
        return None

    new_attempts = int(row["attempts"]) + 1
    cur.execute(
        """
        UPDATE jobs
        SET status = 'running',
            attempts = %(attempts)s,
            locked_at = now(),
            locked_by = %(worker_id)s
        WHERE id = %(job_id)s
        """,
        {"attempts": new_attempts, "worker_id": worker_id, "job_id": row["id"]},
    )
    return JobRecord(
        id=row["id"],
        type=row["type"],
        payload=dict(row["payload"] or {}),
        attempts=new_attempts,
        max_attempts=int(row["max_attempts"]),
    )


def complete_job(cur, job_id: UUID) -> None:
    cur.execute(
        """
        UPDATE jobs
        SET status = 'done',
            finished_at = now(),
            last_error = NULL
        WHERE id = %(job_id)s
        """,
        {"job_id": job_id},
    )


def fail_job(cur, job: JobRecord, error_summary: str) -> None:
    """Retry with exponential backoff while attempts < max_attempts, else mark failed."""
    safe_err = error_summary[:240]
    if job.attempts < job.max_attempts:
        backoff_seconds = min(300, 2 ** job.attempts)
        next_run = datetime.now(timezone.utc) + timedelta(seconds=backoff_seconds)
        cur.execute(
            """
            UPDATE jobs
            SET status = 'queued',
                run_at = %(run_at)s,
                locked_at = NULL,
                locked_by = NULL,
                last_error = %(last_error)s
            WHERE id = %(job_id)s
            """,
            {"run_at": next_run, "last_error": safe_err, "job_id": job.id},
        )
    else:
        cur.execute(
            """
            UPDATE jobs
            SET status = 'failed',
                finished_at = now(),
                last_error = %(last_error)s
            WHERE id = %(job_id)s
            """,
            {"last_error": safe_err, "job_id": job.id},
        )

