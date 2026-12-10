"""Admin endpoints (/api/v1/admin/* — docs/api_spec.md 'Quản trị').

- All routes require `Admin` with MFA step-up verified within 15 minutes (`403 MFA_REQUIRED`).
- Sensitive reads and all mutations record `audit_logs` in the SAME transaction.
- Includes `GET /api/v1/admin/metrics` aggregated from the `events` table.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.config import Settings
from app.core.audit import write_audit_log
from app.core.cursor import decode_cursor, encode_cursor
from app.core.dependencies import (
    get_app_settings,
    get_client_ip,
    get_db,
    get_policy,
    require_admin,
    require_admin_write,
)
from app.core.errors import AppError, error_responses
from app.core.policy import Actor, PolicyService
from app.core.security import hash_ip
from app.db.pool import Database
from app.schemas.admin import (
    AdminMetricsResponse,
    AdminUserDetailResponse,
    AdminUserItem,
    AdminUserListResponse,
    AuditLogItem,
    AuditLogListResponse,
    BanUserRequest,
    ChangeUserRoleRequest,
    SuspendUserRequest,
    UnsuspendUserRequest,
    UserSanctionItem,
)
from app.schemas.auth import UserRole, UserStatus
from app.schemas.common import ErrorCode
from app.schemas.moderation import SanctionType

router = APIRouter(prefix="/admin", tags=["admin"])


def _user_item_from_row(row: dict) -> AdminUserItem:
    return AdminUserItem(
        id=row["id"],
        email=row["email"],
        nickname=row["nickname"],
        role=UserRole(row["role"]),
        status=UserStatus(row["status"]),
        email_verified=bool(row["email_verified"]),
        mfa_enabled=bool(row["mfa_enabled"]),
        created_at=row["created_at"],
        deleted_at=row["deleted_at"],
    )


@router.get(
    "/users",
    status_code=200,
    response_model=AdminUserListResponse,
    summary="List/search user accounts (Admin + 15m MFA step-up)",
    responses=error_responses(400, 401, 403, 429),
)
def list_users(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    status: UserStatus | None = Query(default=None),
    role: UserRole | None = Query(default=None),
    email: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> AdminUserListResponse:
    conditions: list[str] = []
    params: dict[str, object] = {"fetch_limit": limit + 1}

    if status is not None:
        conditions.append("u.status = %(status)s::user_status")
        params["status"] = status.value
    if role is not None:
        conditions.append("u.role = %(role)s::user_role")
        params["role"] = role.value
    if email is not None and email.strip():
        conditions.append("u.email ILIKE %(email_pattern)s")
        params["email_pattern"] = f"%{email.strip()}%"
    if cursor is not None:
        c_ts, c_id = decode_cursor(cursor)
        conditions.append("(u.created_at, u.id) < (%(c_ts)s, %(c_id)s)")
        params["c_ts"] = c_ts
        params["c_id"] = c_id

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""
        SELECT u.id, u.email, pr.nickname, u.role::text AS role, u.status::text AS status,
               (u.email_verified_at IS NOT NULL) AS email_verified,
               u.mfa_enabled, u.created_at, u.deleted_at
        FROM users u
        JOIN profiles pr ON pr.user_id = u.id
        {where_clause}
        ORDER BY u.created_at DESC, u.id DESC
        LIMIT %(fetch_limit)s
    """
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.list_users",
                resource_type="user",
                metadata={"status": status.value if status else None, "role": role.value if role else None},
                ip_hash=ip_digest,
            )
        conn.commit()

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = (
        encode_cursor(page[-1]["created_at"], page[-1]["id"])
        if has_more and page
        else None
    )
    return AdminUserListResponse(
        items=[_user_item_from_row(r) for r in page],
        next_cursor=next_cursor,
    )


@router.get(
    "/users/{user_id}",
    status_code=200,
    response_model=AdminUserDetailResponse,
    summary="Inspect a user account with sanction history (records audit log in same transaction)",
    responses=error_responses(401, 403, 404, 429),
)
def get_user_detail(
    user_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AdminUserDetailResponse:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.id, u.email, pr.nickname, u.role::text AS role, u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       u.mfa_enabled, u.created_at, u.deleted_at
                FROM users u
                JOIN profiles pr ON pr.user_id = u.id
                WHERE u.id = %(uid)s
                """,
                {"uid": user_id},
            )
            u_row = cur.fetchone()
            if u_row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            cur.execute(
                """
                SELECT id, type::text AS type, reason, case_id, created_by, starts_at, ends_at
                FROM user_sanctions
                WHERE user_id = %(uid)s
                ORDER BY starts_at DESC
                """,
                {"uid": user_id},
            )
            s_rows = cur.fetchall()

            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.view_user",
                resource_type="user",
                resource_id=user_id,
                ip_hash=ip_digest,
            )
        conn.commit()

    return AdminUserDetailResponse(
        user=_user_item_from_row(u_row),
        sanctions=[
            UserSanctionItem(
                id=s["id"],
                type=SanctionType(s["type"]),
                reason=s["reason"],
                case_id=s["case_id"],
                created_by=s["created_by"],
                starts_at=s["starts_at"],
                ends_at=s["ends_at"],
            )
            for s in s_rows
        ],
    )


@router.post(
    "/users/{user_id}/suspend",
    status_code=200,
    response_model=AdminUserItem,
    summary="Suspend a user account until ends_at",
    responses=error_responses(400, 401, 403, 404, 429),
)
def suspend_user(
    user_id: UUID,
    body: SuspendUserRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_admin_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AdminUserItem:
    ends_at = body.ends_at if body.ends_at.tzinfo else body.ends_at.replace(tzinfo=timezone.utc)
    if ends_at <= datetime.now(timezone.utc):
        raise AppError(400, ErrorCode.VALIDATION_ERROR, "ends_at must be in the future.")

    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE id = %(uid)s FOR UPDATE", {"uid": user_id})
            if cur.fetchone() is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            cur.execute("UPDATE users SET status = 'suspended' WHERE id = %(uid)s", {"uid": user_id})
            cur.execute(
                """
                INSERT INTO user_sanctions (user_id, type, reason, created_by, ends_at)
                VALUES (%(uid)s, 'suspension', %(reason)s, %(created_by)s, %(ends_at)s)
                """,
                {"uid": user_id, "reason": body.reason, "created_by": actor.user_id, "ends_at": ends_at},
            )
            cur.execute(
                "UPDATE sessions SET revoked_at = now() WHERE user_id = %(uid)s AND revoked_at IS NULL",
                {"uid": user_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.suspend_user",
                resource_type="user",
                resource_id=user_id,
                metadata={"ends_at": ends_at.isoformat()},
                ip_hash=ip_digest,
            )
            cur.execute(
                """
                SELECT u.id, u.email, pr.nickname, u.role::text AS role, u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       u.mfa_enabled, u.created_at, u.deleted_at
                FROM users u
                JOIN profiles pr ON pr.user_id = u.id
                WHERE u.id = %(uid)s
                """,
                {"uid": user_id},
            )
            updated = cur.fetchone()
        conn.commit()
    return _user_item_from_row(updated)


@router.post(
    "/users/{user_id}/unsuspend",
    status_code=200,
    response_model=AdminUserItem,
    summary="Restore a suspended user account to active",
    responses=error_responses(400, 401, 403, 404, 429),
)
def unsuspend_user(
    user_id: UUID,
    body: UnsuspendUserRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_admin_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AdminUserItem:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT status::text AS status FROM users WHERE id = %(uid)s FOR UPDATE", {"uid": user_id})
            row = cur.fetchone()
            if row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            cur.execute("UPDATE users SET status = 'active' WHERE id = %(uid)s", {"uid": user_id})
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.unsuspend_user",
                resource_type="user",
                resource_id=user_id,
                metadata={"previous_status": row["status"], "reason": body.reason[:200]},
                ip_hash=ip_digest,
            )
            cur.execute(
                """
                SELECT u.id, u.email, pr.nickname, u.role::text AS role, u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       u.mfa_enabled, u.created_at, u.deleted_at
                FROM users u
                JOIN profiles pr ON pr.user_id = u.id
                WHERE u.id = %(uid)s
                """,
                {"uid": user_id},
            )
            updated = cur.fetchone()
        conn.commit()
    return _user_item_from_row(updated)


@router.post(
    "/users/{user_id}/ban",
    status_code=200,
    response_model=AdminUserItem,
    summary="Permanently ban a user account",
    responses=error_responses(400, 401, 403, 404, 429),
)
def ban_user(
    user_id: UUID,
    body: BanUserRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_admin_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AdminUserItem:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE id = %(uid)s FOR UPDATE", {"uid": user_id})
            if cur.fetchone() is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            cur.execute("UPDATE users SET status = 'banned' WHERE id = %(uid)s", {"uid": user_id})
            cur.execute(
                """
                INSERT INTO user_sanctions (user_id, type, reason, created_by, ends_at)
                VALUES (%(uid)s, 'ban', %(reason)s, %(created_by)s, NULL)
                """,
                {"uid": user_id, "reason": body.reason, "created_by": actor.user_id},
            )
            cur.execute(
                "UPDATE sessions SET revoked_at = now() WHERE user_id = %(uid)s AND revoked_at IS NULL",
                {"uid": user_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.ban_user",
                resource_type="user",
                resource_id=user_id,
                ip_hash=ip_digest,
            )
            cur.execute(
                """
                SELECT u.id, u.email, pr.nickname, u.role::text AS role, u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       u.mfa_enabled, u.created_at, u.deleted_at
                FROM users u
                JOIN profiles pr ON pr.user_id = u.id
                WHERE u.id = %(uid)s
                """,
                {"uid": user_id},
            )
            updated = cur.fetchone()
        conn.commit()
    return _user_item_from_row(updated)


@router.patch(
    "/users/{user_id}/role",
    status_code=200,
    response_model=AdminUserItem,
    summary="Change a user's role (protects last active admin)",
    responses=error_responses(
        400,
        401,
        403,
        404,
        409,
        429,
        descriptions={
            403: "FORBIDDEN or MFA_REQUIRED",
            409: "LAST_ADMIN",
        },
    ),
)
def change_user_role(
    user_id: UUID,
    body: ChangeUserRoleRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_admin_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AdminUserItem:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, role::text AS role FROM users WHERE id = %(uid)s FOR UPDATE",
                {"uid": user_id},
            )
            target_row = cur.fetchone()
            if target_row is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            cur.execute(
                "SELECT count(*) AS cnt FROM users WHERE role = 'admin' AND status = 'active'"
            )
            active_admins = int(cur.fetchone()["cnt"])

            policy.authorize_admin_role_change(
                actor,
                target_user_id=user_id,
                current_role=target_row["role"],
                new_role=body.role.value,
                active_admin_count=active_admins,
            )

            cur.execute(
                "UPDATE users SET role = %(role)s::user_role WHERE id = %(uid)s",
                {"role": body.role.value, "uid": user_id},
            )
            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.change_role",
                resource_type="user",
                resource_id=user_id,
                metadata={"old_role": target_row["role"], "new_role": body.role.value},
                ip_hash=ip_digest,
            )
            cur.execute(
                """
                SELECT u.id, u.email, pr.nickname, u.role::text AS role, u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       u.mfa_enabled, u.created_at, u.deleted_at
                FROM users u
                JOIN profiles pr ON pr.user_id = u.id
                WHERE u.id = %(uid)s
                """,
                {"uid": user_id},
            )
            updated = cur.fetchone()
        conn.commit()
    return _user_item_from_row(updated)


@router.get(
    "/audit-logs",
    status_code=200,
    response_model=AuditLogListResponse,
    summary="Query append-only audit logs",
    responses=error_responses(400, 401, 403, 429),
)
def list_audit_logs(
    _actor: Annotated[Actor, Depends(require_admin)],
    db: Annotated[Database, Depends(get_db)],
    actor_id: UUID | None = Query(default=None),
    action: str | None = Query(default=None, max_length=128),
    from_ts: datetime | None = Query(default=None, alias="from"),
    to_ts: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None),
) -> AuditLogListResponse:
    conditions: list[str] = []
    params: dict[str, object] = {"fetch_limit": limit + 1}

    if actor_id is not None:
        conditions.append("actor_id = %(actor_id)s")
        params["actor_id"] = actor_id
    if action is not None and action.strip():
        conditions.append("action = %(action)s")
        params["action"] = action.strip()
    if from_ts is not None:
        conditions.append("created_at >= %(from_ts)s")
        params["from_ts"] = from_ts
    if to_ts is not None:
        conditions.append("created_at <= %(to_ts)s")
        params["to_ts"] = to_ts
    if cursor is not None:
        try:
            cursor_id = int(cursor)
        except ValueError as exc:
            raise AppError(400, ErrorCode.VALIDATION_ERROR, "Invalid pagination cursor.") from exc
        conditions.append("id < %(cursor_id)s")
        params["cursor_id"] = cursor_id

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"""
        SELECT id, actor_id, action, resource_type, resource_id, metadata, created_at
        FROM audit_logs
        {where_clause}
        ORDER BY id DESC
        LIMIT %(fetch_limit)s
    """
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = str(page[-1]["id"]) if has_more and page else None

    return AuditLogListResponse(
        items=[
            AuditLogItem(
                id=int(r["id"]),
                actor_id=r["actor_id"],
                action=r["action"],
                resource_type=r["resource_type"],
                resource_id=r["resource_id"],
                metadata=dict(r["metadata"] or {}),
                created_at=r["created_at"],
            )
            for r in page
        ],
        next_cursor=next_cursor,
    )


@router.get(
    "/metrics",
    status_code=200,
    response_model=AdminMetricsResponse,
    summary="Product metrics from `events` table (Admin + 15m MFA step-up)",
    responses=error_responses(400, 401, 403, 429),
)
def get_admin_metrics(
    request: Request,
    actor: Annotated[Actor, Depends(require_admin)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    from_ts: datetime | None = Query(default=None, alias="from"),
    to_ts: datetime | None = Query(default=None, alias="to"),
) -> AdminMetricsResponse:
    now = request.app.state.clock.now()
    resolved_to = to_ts if to_ts is not None else now
    if resolved_to.tzinfo is None:
        resolved_to = resolved_to.replace(tzinfo=timezone.utc)
    resolved_from = from_ts if from_ts is not None else (resolved_to - timedelta(days=30))
    if resolved_from.tzinfo is None:
        resolved_from = resolved_from.replace(tzinfo=timezone.utc)
    if resolved_from > resolved_to:
        raise AppError(400, ErrorCode.VALIDATION_ERROR, "`from` must be earlier than or equal to `to`.")

    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    d7_cutoff = now - timedelta(days=7)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    count(*) FILTER (WHERE event_type = 'story_created') AS posts_created,
                    count(*) FILTER (WHERE event_type = 'similar_shown') AS similar_shown,
                    count(*) FILTER (WHERE event_type = 'resonance_clicked') AS resonance_clicked,
                    count(*) FILTER (WHERE event_type = 'letter_sent') AS letters_sent,
                    count(*) FILTER (WHERE event_type = 'letter_sent' AND (payload->>'seq')::int = 1) AS threads_started,
                    count(*) FILTER (WHERE event_type = 'thread_continued') AS thread_continued
                FROM events
                WHERE created_at >= %(from_ts)s AND created_at <= %(to_ts)s
                """,
                {"from_ts": resolved_from, "to_ts": resolved_to},
            )
            ev = cur.fetchone()

            cur.execute(
                """
                SELECT
                    count(*) AS eligible_users,
                    count(*) FILTER (
                        WHERE EXISTS (
                            SELECT 1 FROM events e
                            WHERE e.user_id = u.id AND e.event_type = 'd7_return'
                        )
                    ) AS returned_users
                FROM users u
                WHERE u.created_at >= %(from_ts)s
                  AND u.created_at <= %(to_ts)s
                  AND u.created_at <= %(d7_cutoff)s
                """,
                {"from_ts": resolved_from, "to_ts": resolved_to, "d7_cutoff": d7_cutoff},
            )
            d7 = cur.fetchone()

            write_audit_log(
                cur,
                actor_id=actor.user_id,
                action="admin.view_metrics",
                resource_type="metrics",
                metadata={"from": resolved_from.isoformat(), "to": resolved_to.isoformat()},
                ip_hash=ip_digest,
            )
        conn.commit()

    posts_created = int(ev["posts_created"])
    similar_shown = int(ev["similar_shown"])
    resonance_clicked = int(ev["resonance_clicked"])
    letters_sent = int(ev["letters_sent"])
    threads_started = int(ev["threads_started"])
    thread_continued = int(ev["thread_continued"])
    d7_eligible = int(d7["eligible_users"])
    d7_returned = int(d7["returned_users"])

    return AdminMetricsResponse(
        from_ts=resolved_from,
        to_ts=resolved_to,
        posts_created=posts_created,
        similar_shown=similar_shown,
        resonance_clicked=resonance_clicked,
        resonance_rate=round(resonance_clicked / similar_shown, 4) if similar_shown > 0 else 0.0,
        letters_sent=letters_sent,
        threads_started=threads_started,
        thread_continued=thread_continued,
        thread_continue_rate=round(thread_continued / threads_started, 4) if threads_started > 0 else 0.0,
        d7_eligible_users=d7_eligible,
        d7_returned_users=d7_returned,
        d7_return=round(d7_returned / d7_eligible, 4) if d7_eligible > 0 else 0.0,
    )

