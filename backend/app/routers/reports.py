"""Content reporting endpoints (/api/v1/reports — docs/api_spec.md section 9)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.core.cursor import decode_cursor, encode_cursor
from app.core.dependencies import (
    get_db,
    get_policy,
    get_rate_limiter,
    require_active_member,
    require_active_member_write,
)
from app.core.errors import error_responses
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import RATE_LIMIT_REPORT_CREATE, RateLimiter
from app.db.pool import Database
from app.schemas.report import (
    CreateReportRequest,
    ReportCreatedResponse,
    ReportMineItem,
    ReportMineListResponse,
    ReportReason,
    ReportStatus,
)

router = APIRouter(prefix="/reports", tags=["reports"])

_PRIORITY_BY_REASON: dict[ReportReason, int] = {
    ReportReason.self_harm: 3,
    ReportReason.minor_safety: 3,
    ReportReason.underage_user: 3,
    ReportReason.harassment: 2,
    ReportReason.hate: 2,
    ReportReason.sexual_content: 2,
    ReportReason.privacy_leak: 2,
    ReportReason.spam: 1,
    ReportReason.other: 1,
}


@router.post(
    "",
    status_code=201,
    response_model=ReportCreatedResponse,
    summary="Report content that the current user can legitimately view",
    responses={
        200: {
            "model": ReportCreatedResponse,
            "description": "Duplicate report by the same user on the same target (returns existing report id)",
        },
        **error_responses(
            400,
            401,
            403,
            404,
            429,
            descriptions={
                404: "NOT_FOUND (target does not exist or is not visible to caller)",
                429: "RATE_LIMITED",
            },
        ),
    },
)
def create_report(
    body: CreateReportRequest,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> ReportCreatedResponse | JSONResponse:
    rate_limiter.check(f"report_create:{actor.user_id}", *RATE_LIMIT_REPORT_CREATE)

    with db.connection() as conn:
        with conn.cursor() as cur:
            target = policy.authorize_report_target(cur, actor, body.target_type, body.target_id)

            # Duplicate report by same reporter on same target -> 200 {id}, no duplicate case.
            if target.target_post_id is not None:
                cur.execute(
                    """
                    SELECT id FROM reports
                    WHERE reporter_id = %(reporter_id)s AND target_post_id = %(target_id)s
                    """,
                    {"reporter_id": actor.user_id, "target_id": target.target_post_id},
                )
            elif target.target_message_id is not None:
                cur.execute(
                    """
                    SELECT id FROM reports
                    WHERE reporter_id = %(reporter_id)s AND target_message_id = %(target_id)s
                    """,
                    {"reporter_id": actor.user_id, "target_id": target.target_message_id},
                )
            else:
                cur.execute(
                    """
                    SELECT id FROM reports
                    WHERE reporter_id = %(reporter_id)s AND target_user_id = %(target_id)s
                    """,
                    {"reporter_id": actor.user_id, "target_id": target.target_user_id},
                )

            existing = cur.fetchone()
            if existing is not None:
                return JSONResponse(
                    status_code=200,
                    content=ReportCreatedResponse(id=existing["id"]).model_dump(mode="json"),
                )

            cur.execute(
                """
                INSERT INTO reports (
                    reporter_id, target_post_id, target_message_id, target_user_id, reason, detail
                )
                VALUES (
                    %(reporter_id)s, %(target_post_id)s, %(target_message_id)s, %(target_user_id)s,
                    %(reason)s::report_reason, %(detail)s
                )
                RETURNING id
                """,
                {
                    "reporter_id": actor.user_id,
                    "target_post_id": target.target_post_id,
                    "target_message_id": target.target_message_id,
                    "target_user_id": target.target_user_id,
                    "reason": body.reason.value,
                    "detail": body.detail,
                },
            )
            report_id = cur.fetchone()["id"]

            priority = _PRIORITY_BY_REASON[body.reason]
            cur.execute(
                """
                INSERT INTO moderation_cases (
                    source, report_id, target_post_id, target_message_id, target_user_id, priority
                )
                VALUES (
                    'user_report', %(report_id)s, %(target_post_id)s, %(target_message_id)s, %(target_user_id)s,
                    %(priority)s
                )
                """,
                {
                    "report_id": report_id,
                    "target_post_id": target.target_post_id,
                    "target_message_id": target.target_message_id,
                    "target_user_id": target.target_user_id,
                    "priority": priority,
                },
            )
        conn.commit()

    return ReportCreatedResponse(id=report_id)


@router.get(
    "/mine",
    status_code=200,
    response_model=ReportMineListResponse,
    summary="List reports submitted by the current user",
    responses=error_responses(400, 401, 403, 429),
)
def list_my_reports(
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> ReportMineListResponse:
    conditions = ["reporter_id = %(reporter_id)s"]
    params: dict[str, object] = {"reporter_id": actor.user_id, "fetch_limit": limit + 1}

    if cursor is not None:
        cursor_ts, cursor_id = decode_cursor(cursor)
        conditions.append("(created_at, id) < (%(cursor_ts)s, %(cursor_id)s)")
        params["cursor_ts"] = cursor_ts
        params["cursor_id"] = cursor_id

    sql = f"""
        SELECT id, status::text AS status, created_at
        FROM reports
        WHERE {' AND '.join(conditions)}
        ORDER BY created_at DESC, id DESC
        LIMIT %(fetch_limit)s
    """
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor = (
        encode_cursor(page_rows[-1]["created_at"], page_rows[-1]["id"])
        if has_more and page_rows
        else None
    )

    return ReportMineListResponse(
        items=[
            ReportMineItem(
                id=r["id"],
                status=ReportStatus(r["status"]),
                created_at=r["created_at"],
            )
            for r in page_rows
        ],
        next_cursor=next_cursor,
    )

