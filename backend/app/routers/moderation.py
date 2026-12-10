"""Moderation endpoints (/api/v1/moderation/* — docs/api_spec.md 'Kiểm duyệt').

- All routes require `Mod` (moderator/admin + mfa_enabled + session MFA verified within 8h).
- Viewing case detail records `audit_logs` (`mod.view_content`) in the SAME transaction.
- Moderators never receive author email, nickname, or raw user_id (`author_ref` is an HMAC ref).
- Moderators cannot resolve cases involving their own content (`403 CONFLICT_OF_INTEREST`).
- Moderators can issue only `warning` or `suspension` <= 7 days; `ban` requires admin via escalate.
- Resolving `approved` on a post publishes it AND enqueues `embed_post`.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.config import Settings
from app.core.audit import write_audit_log
from app.core.dependencies import (
    get_app_settings,
    get_client_ip,
    get_db,
    get_policy,
    require_moderator,
    require_moderator_write,
)
from app.core.errors import AppError, error_responses
from app.core.moderation_service import (
    case_item_from_row,
    escalate_case_service,
    get_case_detail_service,
    resolve_case_service,
)
from app.core.policy import Actor, PolicyService
from app.core.security import hash_ip
from app.db.pool import Database
from app.schemas.common import ErrorCode
from app.schemas.moderation import (
    CaseStatus,
    ClaimCaseResponse,
    EscalateCaseRequest,
    EscalateCaseResponse,
    ModerationCaseDetailResponse,
    ModerationCaseItem,
    ModerationCaseListResponse,
    ResolveCaseRequest,
)

router = APIRouter(prefix="/moderation", tags=["moderation"])


def _encode_queue_cursor(priority: int, created_at: datetime, case_id: UUID) -> str:
    raw = json.dumps(
        {"p": priority, "t": created_at.isoformat(), "i": str(case_id)},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_queue_cursor(cursor: str) -> tuple[int, datetime, UUID]:
    try:
        padding = "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(cursor + padding).decode("utf-8"))
        if not isinstance(data, dict) or set(data) != {"p", "t", "i"}:
            raise ValueError("Invalid cursor")
        return int(data["p"]), datetime.fromisoformat(data["t"]), UUID(data["i"])
    except Exception as exc:
        raise AppError(400, ErrorCode.VALIDATION_ERROR, "Invalid pagination cursor.") from exc


@router.get(
    "/cases",
    status_code=200,
    response_model=ModerationCaseListResponse,
    summary="List moderation cases ordered by priority DESC, created_at ASC",
    responses=error_responses(400, 401, 403, 429),
)
def list_cases(
    _actor: Annotated[Actor, Depends(require_moderator)],
    db: Annotated[Database, Depends(get_db)],
    status: CaseStatus | None = Query(default=CaseStatus.open),
    priority: int | None = Query(default=None, ge=0, le=3),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> ModerationCaseListResponse:
    conditions: list[str] = []
    params: dict[str, object] = {"fetch_limit": limit + 1}

    if status is not None:
        conditions.append("status = %(status)s::case_status")
        params["status"] = status.value
    if priority is not None:
        conditions.append("priority = %(priority)s")
        params["priority"] = priority
    if cursor is not None:
        c_prio, c_ts, c_id = _decode_queue_cursor(cursor)
        conditions.append(
            "(priority < %(c_prio)s OR (priority = %(c_prio)s AND (created_at, id) > (%(c_ts)s, %(c_id)s)))"
        )
        params["c_prio"] = c_prio
        params["c_ts"] = c_ts
        params["c_id"] = c_id

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""
        SELECT id, source::text AS source, status::text AS status, priority,
               target_post_id, target_message_id, target_user_id,
               assigned_to, resolution::text AS resolution, resolution_note,
               created_at, updated_at, resolved_at
        FROM moderation_cases
        {where_clause}
        ORDER BY priority DESC, created_at ASC, id ASC
        LIMIT %(fetch_limit)s
    """
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        _encode_queue_cursor(int(page[-1]["priority"]), page[-1]["created_at"], page[-1]["id"])
        if has_more and page
        else None
    )
    return ModerationCaseListResponse(
        items=[case_item_from_row(r) for r in page],
        next_cursor=next_cursor,
    )


@router.get(
    "/cases/{case_id}",
    status_code=200,
    response_model=ModerationCaseDetailResponse,
    summary="Inspect moderation case detail (records mod.view_content audit log in same transaction)",
    responses=error_responses(401, 403, 404, 429),
)
def get_case_detail(
    case_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_moderator)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ModerationCaseDetailResponse:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    return get_case_detail_service(
        db,
        case_id=case_id,
        actor=actor,
        secret_key=settings.secret_key,
        ip_hash=ip_digest,
    )


@router.post(
    "/cases/{case_id}/claim",
    status_code=200,
    response_model=ClaimCaseResponse,
    summary="Claim an open/escalated moderation case",
    responses=error_responses(
        401,
        403,
        404,
        409,
        429,
        descriptions={
            409: "CASE_ALREADY_CLAIMED or CASE_ALREADY_RESOLVED",
        },
    ),
)
def claim_case(
    case_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_moderator_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ClaimCaseResponse:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status::text AS status, assigned_to
                FROM moderation_cases
                WHERE id = %(case_id)s
                FOR UPDATE
                """,
                {"case_id": case_id},
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")
            if row["status"] == "resolved":
                raise AppError(409, ErrorCode.CASE_ALREADY_RESOLVED, "Case is already resolved.")
            if row["assigned_to"] is not None and row["assigned_to"] != actor.user_id:
                raise AppError(409, ErrorCode.CASE_ALREADY_CLAIMED, "Case is already claimed by another moderator.")

            cur.execute(
                """
                UPDATE moderation_cases
                SET assigned_to = %(mod_id)s, status = 'in_progress'
                WHERE id = %(case_id)s
                """,
                {"mod_id": actor.user_id, "case_id": case_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="mod.claim_case",
                resource_type="moderation_case",
                resource_id=case_id,
                ip_hash=ip_digest,
            )
        conn.commit()

    return ClaimCaseResponse(assigned_to=actor.user_id)


@router.post(
    "/cases/{case_id}/resolve",
    status_code=200,
    response_model=ModerationCaseItem,
    summary="Resolve a moderation case (enforces conflict-of-interest & moderator sanction limits)",
    responses=error_responses(
        400,
        401,
        403,
        404,
        409,
        429,
        descriptions={
            403: "CONFLICT_OF_INTEREST, FORBIDDEN (ban or >7d suspension by moderator), or MFA_REQUIRED",
            409: "CASE_ALREADY_RESOLVED",
        },
    ),
)
def resolve_case(
    case_id: UUID,
    body: ResolveCaseRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_moderator_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ModerationCaseItem:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    return resolve_case_service(
        db,
        case_id=case_id,
        actor=actor,
        policy=policy,
        resolution=body.resolution,
        note=body.note,
        sanction=body.sanction,
        ip_hash=ip_digest,
    )


@router.post(
    "/cases/{case_id}/escalate",
    status_code=200,
    response_model=EscalateCaseResponse,
    summary="Escalate a moderation case to admin",
    responses=error_responses(
        400,
        401,
        403,
        404,
        409,
        429,
        descriptions={409: "CASE_ALREADY_RESOLVED"},
    ),
)
def escalate_case(
    case_id: UUID,
    body: EscalateCaseRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_moderator_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> EscalateCaseResponse:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    return escalate_case_service(
        db,
        case_id=case_id,
        actor=actor,
        note=body.note,
        ip_hash=ip_digest,
    )
