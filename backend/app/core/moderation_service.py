"""Shared moderation case service used by both HTTP API (/moderation/*) and CLI (review_queue).

Guarantees identical state machine transitions, conflict-of-interest checks,
sanction limits, pseudonymous author references (never exposing email/nickname),
and transactional `audit_logs` recording across API and CLI.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.audit import write_audit_log
from app.core.errors import AppError
from app.core.jobs import JOB_EMBED_POST, enqueue_job
from app.core.policy import Actor, PolicyService
from app.core.security import hash_identifier
from app.core.state_machine import validate_message_transition, validate_post_transition
from app.db.pool import Database
from app.schemas.auth import UserStatus
from app.schemas.common import ErrorCode
from app.schemas.moderation import (
    CaseResolution,
    CaseSource,
    CaseStatus,
    EscalateCaseResponse,
    ModerationAIResultItem,
    ModerationAuthorRef,
    ModerationCaseDetailResponse,
    ModerationCaseItem,
    ModerationReportItem,
    ModerationTarget,
    ModerationTargetMessage,
    ModerationTargetPost,
    ModerationTargetUser,
    SanctionInput,
)


def case_item_from_row(row: dict[str, Any]) -> ModerationCaseItem:
    if row["target_post_id"] is not None:
        target_type, target_id = "post", row["target_post_id"]
    elif row["target_message_id"] is not None:
        target_type, target_id = "message", row["target_message_id"]
    else:
        target_type, target_id = "user", row["target_user_id"]

    return ModerationCaseItem(
        id=row["id"],
        source=CaseSource(row["source"]),
        status=CaseStatus(row["status"]),
        priority=int(row["priority"]),
        target_type=target_type,
        target_id=target_id,
        assigned_to=row["assigned_to"],
        resolution=CaseResolution(row["resolution"]) if row["resolution"] else None,
        resolution_note=row["resolution_note"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        resolved_at=row["resolved_at"],
    )


def pseudonymous_author_ref(author_id: UUID, secret_key: str) -> str:
    digest = hash_identifier("mod_author_ref", str(author_id), secret_key)
    return f"author_{digest[:16]}"


def get_case_detail_service(
    db: Database,
    *,
    case_id: UUID,
    actor: Actor,
    secret_key: str,
    ip_hash: str | None = None,
    extra_audit_metadata: dict[str, Any] | None = None,
) -> ModerationCaseDetailResponse:
    """Load moderation case detail and write `mod.view_content` audit log in the SAME transaction."""
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, source::text AS source, report_id, status::text AS status, priority,
                       target_post_id, target_message_id, target_user_id,
                       assigned_to, resolution::text AS resolution, resolution_note,
                       created_at, updated_at, resolved_at
                FROM moderation_cases
                WHERE id = %(case_id)s
                """,
                {"case_id": case_id},
            )
            c_row = cur.fetchone()
            if c_row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            target: ModerationTarget | None = None
            author_id: UUID | None = None
            ai_rows: list[dict[str, Any]] = []
            report_rows: list[dict[str, Any]] = []

            if c_row["target_post_id"] is not None:
                pid = c_row["target_post_id"]
                cur.execute(
                    """
                    SELECT id, user_id, type::text AS type, content, status::text AS status,
                           risk_level::text AS risk_level, is_anonymous, created_at, published_at
                    FROM posts WHERE id = %(pid)s
                    """,
                    {"pid": pid},
                )
                p_row = cur.fetchone()
                if p_row is not None:
                    author_id = p_row["user_id"]
                    target = ModerationTargetPost(
                        id=p_row["id"],
                        type=p_row["type"],
                        content=p_row["content"],
                        status=p_row["status"],
                        risk_level=p_row["risk_level"],
                        is_anonymous=bool(p_row["is_anonymous"]),
                        created_at=p_row["created_at"],
                        published_at=p_row["published_at"],
                    )
                cur.execute(
                    """
                    SELECT id, task_type::text AS task_type, model_name, prompt_version,
                           risk_level::text AS risk_level, result_json, parse_ok, latency_ms, created_at
                    FROM ai_results
                    WHERE target_post_id = %(pid)s
                    ORDER BY created_at DESC
                    """,
                    {"pid": pid},
                )
                ai_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, reason::text AS reason, detail, status::text AS status, created_at
                    FROM reports
                    WHERE target_post_id = %(pid)s
                    ORDER BY created_at DESC
                    """,
                    {"pid": pid},
                )
                report_rows = cur.fetchall()

            elif c_row["target_message_id"] is not None:
                mid = c_row["target_message_id"]
                cur.execute(
                    """
                    SELECT id, thread_id, sender_id, seq, content, status::text AS status,
                           risk_level::text AS risk_level, created_at, deliver_at
                    FROM letter_messages WHERE id = %(mid)s
                    """,
                    {"mid": mid},
                )
                m_row = cur.fetchone()
                if m_row is not None:
                    author_id = m_row["sender_id"]
                    target = ModerationTargetMessage(
                        id=m_row["id"],
                        thread_id=m_row["thread_id"],
                        seq=int(m_row["seq"]),
                        content=m_row["content"],
                        status=m_row["status"],
                        risk_level=m_row["risk_level"],
                        created_at=m_row["created_at"],
                        deliver_at=m_row["deliver_at"],
                    )
                cur.execute(
                    """
                    SELECT id, task_type::text AS task_type, model_name, prompt_version,
                           risk_level::text AS risk_level, result_json, parse_ok, latency_ms, created_at
                    FROM ai_results
                    WHERE target_message_id = %(mid)s
                    ORDER BY created_at DESC
                    """,
                    {"mid": mid},
                )
                ai_rows = cur.fetchall()
                cur.execute(
                    """
                    SELECT id, reason::text AS reason, detail, status::text AS status, created_at
                    FROM reports
                    WHERE target_message_id = %(mid)s
                    ORDER BY created_at DESC
                    """,
                    {"mid": mid},
                )
                report_rows = cur.fetchall()

            elif c_row["target_user_id"] is not None:
                author_id = c_row["target_user_id"]
                cur.execute(
                    "SELECT status::text AS status, created_at FROM users WHERE id = %(uid)s",
                    {"uid": author_id},
                )
                u_row = cur.fetchone()
                if u_row is not None:
                    target = ModerationTargetUser(
                        status=UserStatus(u_row["status"]),
                        created_at=u_row["created_at"],
                    )
                cur.execute(
                    """
                    SELECT id, reason::text AS reason, detail, status::text AS status, created_at
                    FROM reports
                    WHERE target_user_id = %(uid)s
                    ORDER BY created_at DESC
                    """,
                    {"uid": author_id},
                )
                report_rows = cur.fetchall()

            author_ref: ModerationAuthorRef | None = None
            if author_id is not None:
                cur.execute(
                    """
                    SELECT u.status::text AS status,
                           (SELECT count(*) FROM user_sanctions s WHERE s.user_id = u.id) AS sanctions_count
                    FROM users u
                    WHERE u.id = %(uid)s
                    """,
                    {"uid": author_id},
                )
                au_row = cur.fetchone()
                if au_row is not None:
                    author_ref = ModerationAuthorRef(
                        ref=pseudonymous_author_ref(author_id, secret_key),
                        prior_sanctions_count=int(au_row["sanctions_count"]),
                        account_status=UserStatus(au_row["status"]),
                    )

            metadata: dict[str, Any] = {
                "target_type": (
                    "post"
                    if c_row["target_post_id"]
                    else "message" if c_row["target_message_id"] else "user"
                )
            }
            if extra_audit_metadata:
                metadata.update(extra_audit_metadata)

            # Mandatory audit log in the SAME transaction as reading user content.
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="mod.view_content",
                resource_type="moderation_case",
                resource_id=case_id,
                metadata=metadata,
                ip_hash=ip_hash,
            )
        conn.commit()

    return ModerationCaseDetailResponse(
        case=case_item_from_row(c_row),
        target=target,
        ai=[
            ModerationAIResultItem(
                id=r["id"],
                task_type=r["task_type"],
                model_name=r["model_name"],
                prompt_version=r["prompt_version"],
                risk_level=r["risk_level"],
                result_json=r["result_json"],
                parse_ok=bool(r["parse_ok"]),
                latency_ms=r["latency_ms"],
                created_at=r["created_at"],
            )
            for r in ai_rows
        ],
        reports=[
            ModerationReportItem(
                id=r["id"],
                reason=r["reason"],
                detail=r["detail"],
                status=r["status"],
                created_at=r["created_at"],
            )
            for r in report_rows
        ],
        author_ref=author_ref,
    )


def resolve_case_service(
    db: Database,
    *,
    case_id: UUID,
    actor: Actor,
    policy: PolicyService,
    resolution: CaseResolution,
    note: str | None = None,
    sanction: SanctionInput | None = None,
    ip_hash: str | None = None,
    extra_audit_metadata: dict[str, Any] | None = None,
) -> ModerationCaseItem:
    """Resolve a moderation case using the canonical state machine and policy checks."""
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, source::text AS source, report_id, status::text AS status, priority,
                       target_post_id, target_message_id, target_user_id, assigned_to
                FROM moderation_cases
                WHERE id = %(case_id)s
                FOR UPDATE
                """,
                {"case_id": case_id},
            )
            c_row = cur.fetchone()
            if c_row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
            if c_row["status"] == "resolved":
                raise AppError(409, ErrorCode.CASE_ALREADY_RESOLVED, "Case is already resolved.")

            target_author_id: UUID | None = None
            post_status: str | None = None
            msg_status: str | None = None

            if c_row["target_post_id"] is not None:
                cur.execute(
                    "SELECT user_id, status::text AS status FROM posts WHERE id = %(pid)s FOR UPDATE",
                    {"pid": c_row["target_post_id"]},
                )
                p_row = cur.fetchone()
                if p_row is not None:
                    target_author_id = p_row["user_id"]
                    post_status = p_row["status"]
            elif c_row["target_message_id"] is not None:
                cur.execute(
                    "SELECT sender_id, status::text AS status FROM letter_messages WHERE id = %(mid)s FOR UPDATE",
                    {"mid": c_row["target_message_id"]},
                )
                m_row = cur.fetchone()
                if m_row is not None:
                    target_author_id = m_row["sender_id"]
                    msg_status = m_row["status"]
            elif c_row["target_user_id"] is not None:
                target_author_id = c_row["target_user_id"]

            policy.authorize_case_resolution(
                actor,
                target_author_id=target_author_id,
                sanction_type=sanction.type.value if sanction else None,
                sanction_ends_at=sanction.ends_at if sanction else None,
            )

            if c_row["target_post_id"] is not None and post_status is not None:
                pid = c_row["target_post_id"]
                if resolution == CaseResolution.approved:
                    if post_status == "crisis":
                        validate_post_transition("crisis", "in_review")
                        validate_post_transition("in_review", "published")
                    elif post_status != "published":
                        validate_post_transition(post_status, "published")

                    if post_status != "published":
                        cur.execute(
                            """
                            UPDATE posts
                            SET status = 'published', published_at = COALESCE(published_at, now())
                            WHERE id = %(pid)s
                            """,
                            {"pid": pid},
                        )
                        enqueue_job(
                            cur,
                            job_type=JOB_EMBED_POST,
                            payload={"post_id": str(pid)},
                            idempotency_key=f"embed_post:{pid}",
                        )
                elif resolution == CaseResolution.rejected and post_status in ("pending", "in_review"):
                    validate_post_transition(post_status, "rejected")
                    cur.execute("UPDATE posts SET status = 'rejected' WHERE id = %(pid)s", {"pid": pid})
                elif resolution in (CaseResolution.removed, CaseResolution.sanctioned) and post_status in (
                    "in_review",
                    "published",
                    "crisis",
                ):
                    validate_post_transition(post_status, "removed")
                    cur.execute(
                        "UPDATE posts SET status = 'removed', removed_at = COALESCE(removed_at, now()) WHERE id = %(pid)s",
                        {"pid": pid},
                    )
                    cur.execute(
                        """
                        UPDATE letter_messages
                        SET status = 'cancelled'
                        WHERE status IN ('pending', 'scheduled', 'in_review')
                          AND thread_id IN (
                              SELECT id FROM letter_threads WHERE post_id = %(pid)s AND status = 'pending'
                          )
                        """,
                        {"pid": pid},
                    )
                    cur.execute(
                        """
                        UPDATE letter_threads
                        SET status = 'declined', closed_at = now(), closed_by = %(actor_id)s
                        WHERE post_id = %(pid)s AND status = 'pending'
                        """,
                        {"pid": pid, "actor_id": actor.user_id},
                    )

            elif c_row["target_message_id"] is not None and msg_status is not None:
                mid = c_row["target_message_id"]
                if resolution == CaseResolution.approved and msg_status in ("pending", "in_review"):
                    validate_message_transition(msg_status, "scheduled")
                    cur.execute("UPDATE letter_messages SET status = 'scheduled' WHERE id = %(mid)s", {"mid": mid})
                elif resolution in (
                    CaseResolution.rejected,
                    CaseResolution.removed,
                    CaseResolution.sanctioned,
                ) and msg_status in ("pending", "in_review"):
                    validate_message_transition(msg_status, "rejected")
                    cur.execute("UPDATE letter_messages SET status = 'rejected' WHERE id = %(mid)s", {"mid": mid})

            if sanction is not None and target_author_id is not None:
                ends_at = sanction.ends_at if sanction.type.value == "suspension" else None
                cur.execute(
                    """
                    INSERT INTO user_sanctions (user_id, type, reason, case_id, created_by, ends_at)
                    VALUES (%(uid)s, %(type)s::sanction_type, %(reason)s, %(case_id)s, %(created_by)s, %(ends_at)s)
                    """,
                    {
                        "uid": target_author_id,
                        "type": sanction.type.value,
                        "reason": sanction.reason,
                        "case_id": case_id,
                        "created_by": actor.user_id,
                        "ends_at": ends_at,
                    },
                )
                if sanction.type.value == "suspension":
                    cur.execute("UPDATE users SET status = 'suspended' WHERE id = %(uid)s", {"uid": target_author_id})
                    cur.execute(
                        "UPDATE sessions SET revoked_at = now() WHERE user_id = %(uid)s AND revoked_at IS NULL",
                        {"uid": target_author_id},
                    )
                elif sanction.type.value == "ban":
                    cur.execute("UPDATE users SET status = 'banned' WHERE id = %(uid)s", {"uid": target_author_id})
                    cur.execute(
                        "UPDATE sessions SET revoked_at = now() WHERE user_id = %(uid)s AND revoked_at IS NULL",
                        {"uid": target_author_id},
                    )

            cur.execute(
                """
                UPDATE moderation_cases
                SET status = 'resolved',
                    assigned_to = COALESCE(assigned_to, %(mod_id)s),
                    resolution = %(resolution)s::case_resolution,
                    resolution_note = %(note)s,
                    resolved_at = now()
                WHERE id = %(case_id)s
                RETURNING id, source::text AS source, status::text AS status, priority,
                          target_post_id, target_message_id, target_user_id,
                          assigned_to, resolution::text AS resolution, resolution_note,
                          created_at, updated_at, resolved_at
                """,
                {
                    "mod_id": actor.user_id,
                    "resolution": resolution.value,
                    "note": note,
                    "case_id": case_id,
                },
            )
            updated = cur.fetchone()

            if c_row["report_id"] is not None:
                rep_status = "dismissed" if resolution == CaseResolution.dismissed else "actioned"
                cur.execute(
                    "UPDATE reports SET status = %(st)s::report_status WHERE id = %(rid)s",
                    {"st": rep_status, "rid": c_row["report_id"]},
                )

            metadata: dict[str, Any] = {
                "resolution": resolution.value,
                "sanction_type": sanction.type.value if sanction else None,
            }
            if extra_audit_metadata:
                metadata.update(extra_audit_metadata)

            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="mod.resolve_case",
                resource_type="moderation_case",
                resource_id=case_id,
                metadata=metadata,
                ip_hash=ip_hash,
            )
        conn.commit()

    return case_item_from_row(updated)


def escalate_case_service(
    db: Database,
    *,
    case_id: UUID,
    actor: Actor,
    note: str | None = None,
    ip_hash: str | None = None,
    extra_audit_metadata: dict[str, Any] | None = None,
) -> EscalateCaseResponse:
    """Escalate an open/in_progress moderation case to admin and write `mod.escalate_case` audit log."""
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status::text AS status FROM moderation_cases WHERE id = %(case_id)s FOR UPDATE",
                {"case_id": case_id},
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
            if row["status"] == "resolved":
                raise AppError(409, ErrorCode.CASE_ALREADY_RESOLVED, "Case is already resolved.")

            cur.execute(
                """
                UPDATE moderation_cases
                SET status = 'escalated', resolution_note = %(note)s
                WHERE id = %(case_id)s
                """,
                {"note": note, "case_id": case_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="mod.escalate_case",
                resource_type="moderation_case",
                resource_id=case_id,
                metadata=dict(extra_audit_metadata) if extra_audit_metadata else None,
                ip_hash=ip_hash,
            )
        conn.commit()

    return EscalateCaseResponse(status=CaseStatus.escalated)
