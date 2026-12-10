"""Background job worker consuming PostgreSQL `jobs` table via FOR UPDATE SKIP LOCKED.

Handles:
- `safety_check`: runs Safety Agent on pending posts and letter_messages.
- `embed_post`: idempotently embeds published posts into `post_embeddings`.
- `deliver_letters`: delivers due scheduled letters (periodic every 60s or via job).
- `expire_threads`: expires stale pending (>7d) and idle active (>30d) threads.
"""
from __future__ import annotations

import logging
import os
import socket
import time
from typing import Callable, Sequence
from uuid import UUID

from app.config import get_settings
from app.core.anonymize_service import anonymize_deleted_user, purge_deleted_content
from app.core.cleanup_service import cleanup_expired_data
from app.core.clock import Clock, SystemClock
from app.core.delivery_service import deliver_due_letters, expire_stale_threads
from app.core.embedding_service import EmbeddingService, build_embedding_provider
from app.core.jobs import (
    JOB_ANONYMIZE_USER,
    JOB_CLEANUP_EXPIRED,
    JOB_DELIVER_LETTERS,
    JOB_EMBED_POST,
    JOB_EXPIRE_THREADS,
    JOB_PURGE_DELETED_CONTENT,
    JOB_SAFETY_CHECK,
    JobRecord,
    claim_next_job,
    complete_job,
    fail_job,
)
from app.core.safety_service import SafetyService, build_default_llm_client
from app.db.pool import Database

logger = logging.getLogger("afterhours.worker")

JobHandler = Callable[[JobRecord], None]


class JobWorker:
    """Executes queued jobs from `jobs` table and periodic delivery/expiry passes without Redis."""

    def __init__(
        self,
        db: Database,
        safety_service: SafetyService,
        *,
        embedding_service: EmbeddingService | None = None,
        clock: Clock | None = None,
        pending_ttl_days: int = 7,
        idle_ttl_days: int = 30,
        worker_id: str | None = None,
    ) -> None:
        self.db = db
        self.safety_service = safety_service
        self.embedding_service = embedding_service
        self.clock = clock or SystemClock()
        self.pending_ttl_days = pending_ttl_days
        self.idle_ttl_days = idle_ttl_days
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self._handlers: dict[str, JobHandler] = {
            JOB_SAFETY_CHECK: self._handle_safety_check,
            JOB_EMBED_POST: self._handle_embed_post,
            JOB_DELIVER_LETTERS: self._handle_deliver_letters,
            JOB_EXPIRE_THREADS: self._handle_expire_threads,
            JOB_CLEANUP_EXPIRED: self._handle_cleanup_expired,
            JOB_ANONYMIZE_USER: self._handle_anonymize_user,
            JOB_PURGE_DELETED_CONTENT: self._handle_purge_deleted_content,
        }

    def register_handler(self, job_type: str, handler: JobHandler) -> None:
        self._handlers[job_type] = handler

    def _handle_safety_check(self, job: JobRecord) -> None:
        target_type = job.payload.get("target_type")
        target_id_raw = job.payload.get("target_id")
        if not target_id_raw:
            raise ValueError("Missing target_id in safety_check payload")
        target_id = UUID(str(target_id_raw))

        if target_type == "post":
            self.safety_service.process_post(self.db, target_id)
        elif target_type == "message":
            self.safety_service.process_message(self.db, target_id)
        else:
            raise ValueError(f"Unsupported safety_check target_type: {target_type!r}")

    def _handle_embed_post(self, job: JobRecord) -> None:
        if self.embedding_service is None:
            raise RuntimeError("EmbeddingService is not configured on this worker")
        post_id_raw = job.payload.get("post_id")
        if not post_id_raw:
            raise ValueError("Missing post_id in embed_post payload")
        self.embedding_service.embed_post(self.db, UUID(str(post_id_raw)))

    def _handle_deliver_letters(self, _job: JobRecord) -> None:
        self.run_delivery_pass()

    def _handle_expire_threads(self, _job: JobRecord) -> None:
        self.run_expiry_pass()

    def _handle_cleanup_expired(self, _job: JobRecord) -> None:
        self.run_cleanup_pass()

    def _handle_anonymize_user(self, job: JobRecord) -> None:
        uid_raw = job.payload.get("user_id")
        if not uid_raw:
            raise ValueError("Missing user_id in anonymize_user payload")
        anonymize_deleted_user(self.db, UUID(str(uid_raw)))

    def _handle_purge_deleted_content(self, _job: JobRecord) -> None:
        self.run_purge_pass()

    def run_delivery_pass(self) -> dict[str, int]:
        return deliver_due_letters(
            self.db,
            clock=self.clock,
            pending_ttl_days=self.pending_ttl_days,
            idle_ttl_days=self.idle_ttl_days,
        )

    def run_expiry_pass(self) -> dict[str, int]:
        return expire_stale_threads(
            self.db,
            clock=self.clock,
            pending_ttl_days=self.pending_ttl_days,
            idle_ttl_days=self.idle_ttl_days,
        )

    def run_cleanup_pass(self) -> dict[str, int]:
        return cleanup_expired_data(self.db, clock=self.clock)

    def run_purge_pass(self) -> dict[str, int]:
        return purge_deleted_content(self.db, clock=self.clock)

    def run_once(
        self,
        *,
        job_types: Sequence[str] | None = None,
        idempotency_key: str | None = None,
    ) -> bool:
        """Claim and process at most one due job. Returns True if a job was processed."""
        with self.db.connection() as conn:
            with conn.cursor() as cur:
                job = claim_next_job(
                    cur,
                    worker_id=self.worker_id,
                    job_types=job_types,
                    idempotency_key=idempotency_key,
                )
            conn.commit()

        if job is None:
            return False

        handler = self._handlers.get(job.type)
        try:
            if handler is None:
                raise ValueError(f"No handler registered for job type {job.type!r}")
            handler(job)
        except Exception as exc:  # noqa: BLE001
            # Never log user content; only log job id, type, and exception class name.
            logger.warning("Job %s (%s) failed: %s", job.id, job.type, type(exc).__name__)
            with self.db.connection() as conn:
                with conn.cursor() as cur:
                    fail_job(cur, job, type(exc).__name__)
                conn.commit()
            return True

        with self.db.connection() as conn:
            with conn.cursor() as cur:
                complete_job(cur, job.id)
            conn.commit()
        return True

    def run_forever(
        self,
        *,
        poll_interval: float = 0.5,
        maintenance_interval: float = 60.0,
        cleanup_interval: float = 3600.0,
    ) -> None:
        last_maintenance = 0.0
        last_cleanup = 0.0
        while True:
            did_work = self.run_once()
            now_mono = time.monotonic()
            if now_mono - last_maintenance >= maintenance_interval:
                try:
                    self.run_delivery_pass()
                    self.run_expiry_pass()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Periodic maintenance pass failed: %s", type(exc).__name__)
                last_maintenance = now_mono
            if now_mono - last_cleanup >= cleanup_interval:
                try:
                    self.run_cleanup_pass()
                    self.run_purge_pass()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Periodic cleanup/purge pass failed: %s", type(exc).__name__)
                last_cleanup = now_mono
            if not did_work:
                time.sleep(poll_interval)


def main() -> int:
    settings = get_settings()
    if settings.app_env == "production" and not settings.safety_mode_raw:
        raise RuntimeError(
            "SAFETY_MODE must be explicitly set to 'manual_review' or 'auto' when APP_ENV=production."
        )
    if settings.app_env == "production" and settings.safety_mode == "manual_review" and not settings.invite_only:
        logger.warning(
            "SECURITY/OPS WARNING: Worker running in APP_ENV=production with SAFETY_MODE=manual_review "
            "and INVITE_ONLY=false. Consider setting INVITE_ONLY=true during closed beta."
        )
    db = Database(settings.database_url)
    db.open()
    try:
        llm_client, model_name = build_default_llm_client(
            settings.safety_model,
            safety_dev_stub=settings.safety_dev_stub,
            app_env=settings.app_env,
        )
        safety_service = SafetyService(
            llm_client=llm_client,
            model_name=model_name,
            safety_mode=settings.safety_mode,
        )
        emb_provider = build_embedding_provider(settings.embedding_provider, dim=settings.embedding_dim)
        embedding_service = EmbeddingService(
            provider=emb_provider,
            dim=settings.embedding_dim,
            similar_max=settings.similar_max,
            similar_threshold=settings.similar_threshold,
        )
        worker = JobWorker(
            db,
            safety_service,
            embedding_service=embedding_service,
            pending_ttl_days=settings.thread_pending_ttl_days,
            idle_ttl_days=settings.thread_idle_ttl_days,
        )
        logger.info("AFTERHOURS worker started (%s)", worker.worker_id)
        worker.run_forever()
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
