"""Authentication and session endpoints (/api/v1/auth — docs/api_spec.md section 4)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Request, Response

from app.config import Settings
from app.core.anonymize_service import (
    apply_immediate_account_deletion_effects,
    enqueue_anonymize_user_job,
)
from app.core.dependencies import (
    get_app_settings,
    get_client_ip,
    get_db,
    get_email_sender,
    get_policy,
    get_rate_limiter,
    require_active_member,
    require_active_member_write,
    require_member_allow_restricted,
    require_member_write_allow_restricted,
)
from app.core.email import EmailSender
from app.core.errors import AppError, error_responses
from app.core.invites import consume_invite_code_in_tx, invalid_invite_error
from app.core.night_post_office import compute_night_window
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import (
    RATE_LIMIT_FORGOT_PASSWORD,
    RATE_LIMIT_INVITE_FAIL,
    RATE_LIMIT_LOGIN,
    RATE_LIMIT_PUBLIC_TOKEN,
    RATE_LIMIT_REGISTER,
    RATE_LIMIT_RESEND_VERIFICATION,
    RateLimiter,
)
from app.core.security import (
    compute_csrf_token,
    dummy_verify_password,
    generate_token,
    hash_identifier,
    hash_ip,
    hash_password,
    hash_token,
    verify_password,
)
from app.db.pool import Database
from app.schemas.auth import (
    AuthUserResponse,
    AuthUserSummary,
    DeleteAccountRequest,
    DemoStatusResponse,
    ForgotPasswordRequest,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SessionItem,
    SessionListResponse,
    UserRole,
    UserStatus,
    VerifyEmailRequest,
)
from app.schemas.common import AcceptedResponse, ErrorCode

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_auth_cookies(
    response: Response,
    *,
    raw_session_token: str,
    csrf_token: str,
    settings: Settings,
) -> None:
    max_age = settings.session_ttl_days * 24 * 60 * 60
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.headers["X-CSRF-Token"] = csrf_token


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(key=settings.session_cookie_name, path="/")
    response.delete_cookie(key=settings.csrf_cookie_name, path="/")


def _create_session(
    cur,
    *,
    user_id: UUID,
    user_agent: str | None,
    client_ip: str,
    settings: Settings,
) -> tuple[str, str]:
    raw_token = generate_token()
    token_hash = hash_token(raw_token)
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.session_ttl_days)
    ip_digest = hash_ip(client_ip, settings.secret_key)
    cur.execute(
        """
        INSERT INTO sessions (user_id, token_hash, user_agent, ip_hash, expires_at)
        VALUES (%(user_id)s, %(token_hash)s, %(user_agent)s, %(ip_hash)s, %(expires_at)s)
        RETURNING id
        """,
        {
            "user_id": user_id,
            "token_hash": token_hash,
            "user_agent": (user_agent or "")[:512] or None,
            "ip_hash": ip_digest,
            "expires_at": expires_at,
        },
    )
    session_id = cur.fetchone()["id"]
    csrf_token = compute_csrf_token(str(session_id), token_hash, settings.secret_key)
    return raw_token, csrf_token


def _create_auth_token(
    cur,
    *,
    user_id: UUID,
    token_type: str,
    ttl_hours: int,
    now: datetime | None = None,
) -> str:
    raw_token = generate_token()
    token_hash = hash_token(raw_token)
    base_ts = now or datetime.now(timezone.utc)
    expires_at = base_ts + timedelta(hours=ttl_hours)
    cur.execute(
        """
        INSERT INTO auth_tokens (user_id, type, token_hash, expires_at)
        VALUES (%(user_id)s, %(token_type)s::auth_token_type, %(token_hash)s, %(expires_at)s)
        """,
        {
            "user_id": user_id,
            "token_type": token_type,
            "token_hash": token_hash,
            "expires_at": expires_at,
        },
    )
    return raw_token


@router.post(
    "/register",
    status_code=201,
    response_model=AuthUserResponse,
    summary="Register a new 18+ account",
    responses=error_responses(
        400,
        409,
        429,
        descriptions={
            400: "VALIDATION_ERROR (including invalid invite_code with details.field='invite_code' when INVITE_ONLY=true) or AGE_NOT_CONFIRMED",
            409: "EMAIL_TAKEN or NICKNAME_TAKEN",
            429: "RATE_LIMITED",
        },
    ),
)
def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    email_sender: Annotated[EmailSender, Depends(get_email_sender)],
) -> AuthUserResponse:
    client_ip = get_client_ip(request)
    ip_digest = hash_ip(client_ip, settings.secret_key)
    now = request.app.state.clock.now()

    if settings.invite_only:
        rate_limiter.assert_not_exceeded(f"invite_fail:{ip_digest}", *RATE_LIMIT_INVITE_FAIL)
        rate_limiter.assert_not_exceeded(f"register:{ip_digest}", *RATE_LIMIT_REGISTER)
        if body.invite_code is None or not body.invite_code.strip():
            rate_limiter.record_hit(f"invite_fail:{ip_digest}", RATE_LIMIT_INVITE_FAIL[1])
            raise invalid_invite_error()
    else:
        rate_limiter.check(f"register:{ip_digest}", *RATE_LIMIT_REGISTER)

    if not settings.invite_only and body.confirm_18 is not True:
        raise AppError(400, ErrorCode.AGE_NOT_CONFIRMED, "You must confirm that you are 18 or older.")

    pw_hash = hash_password(body.password)
    email_value = str(body.email).strip()
    invite_failed = False

    try:
        with db.connection() as conn:
            with conn.cursor() as cur:
                invited_by_code_id: UUID | None = None
                if settings.invite_only:
                    invited_by_code_id = consume_invite_code_in_tx(
                        cur, raw_code=body.invite_code, now=now
                    )
                    if invited_by_code_id is None:
                        invite_failed = True
                        conn.rollback()
                    elif body.confirm_18 is not True:
                        conn.rollback()
                        raise AppError(
                            400,
                            ErrorCode.AGE_NOT_CONFIRMED,
                            "You must confirm that you are 18 or older.",
                        )

                if not invite_failed:
                    cur.execute(
                        """
                        INSERT INTO users (
                            email, password_hash, confirmed_18_at, terms_version,
                            terms_accepted_at, invited_by_code_id
                        )
                        VALUES (
                            %(email)s, %(password_hash)s, now(), %(terms_version)s,
                            now(), %(invited_by_code_id)s
                        )
                        RETURNING id, email
                        """,
                        {
                            "email": email_value,
                            "password_hash": pw_hash,
                            "terms_version": body.terms_version,
                            "invited_by_code_id": invited_by_code_id,
                        },
                    )
                    user_row = cur.fetchone()
                    user_id = user_row["id"]

                    cur.execute(
                        """
                        INSERT INTO profiles (user_id, nickname)
                        VALUES (%(user_id)s, %(nickname)s)
                        """,
                        {"user_id": user_id, "nickname": body.nickname},
                    )

                    raw_verify_token = _create_auth_token(
                        cur,
                        user_id=user_id,
                        token_type="email_verify",
                        ttl_hours=settings.email_verify_ttl_hours,
                        now=now,
                    )
                    raw_session_token, csrf_token = _create_session(
                        cur,
                        user_id=user_id,
                        user_agent=request.headers.get("user-agent"),
                        client_ip=client_ip,
                        settings=settings,
                    )
                    conn.commit()
    except psycopg.errors.UniqueViolation as exc:
        constraint = exc.diag.constraint_name or ""
        if "email" in constraint:
            raise AppError(409, ErrorCode.EMAIL_TAKEN, "This email is already registered.") from exc
        if "nickname" in constraint:
            raise AppError(409, ErrorCode.NICKNAME_TAKEN, "This nickname is already taken.") from exc
        raise AppError(409, ErrorCode.ACTION_NOT_ALLOWED, "Account already exists.") from exc

    if invite_failed:
        rate_limiter.record_hit(f"invite_fail:{ip_digest}", RATE_LIMIT_INVITE_FAIL[1])
        raise invalid_invite_error()

    if settings.invite_only:
        rate_limiter.record_hit(f"register:{ip_digest}", RATE_LIMIT_REGISTER[1])

    email_sender.send_verification_email(user_row["email"], raw_verify_token)
    _set_auth_cookies(
        response,
        raw_session_token=raw_session_token,
        csrf_token=csrf_token,
        settings=settings,
    )
    return AuthUserResponse(
        user=AuthUserSummary(
            id=user_id,
            email=user_row["email"],
            nickname=body.nickname,
            email_verified=False,
        )
    )


@router.post(
    "/login",
    status_code=200,
    response_model=AuthUserResponse,
    summary="Sign in with email and password",
    responses=error_responses(
        400,
        401,
        403,
        429,
        descriptions={
            401: "INVALID_CREDENTIALS",
            403: "ACCOUNT_RESTRICTED",
            429: "RATE_LIMITED",
        },
    ),
)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> AuthUserResponse:
    client_ip = get_client_ip(request)
    ip_digest = hash_ip(client_ip, settings.secret_key)
    email_digest = hash_identifier("login_email", str(body.email), settings.secret_key)
    rate_limiter.check(f"login:{ip_digest}:{email_digest}", *RATE_LIMIT_LOGIN)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT u.id, u.email, u.password_hash, u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       pr.nickname
                FROM users u
                JOIN profiles pr ON pr.user_id = u.id
                WHERE u.email = %(email)s
                """,
                {"email": str(body.email).strip()},
            )
            row = cur.fetchone()
            if row is None or row["status"] == "deleted":
                dummy_verify_password(body.password)
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid email or password.")

            if not verify_password(row["password_hash"], body.password):
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid email or password.")

            if row["status"] in ("suspended", "banned"):
                raise AppError(403, ErrorCode.ACCOUNT_RESTRICTED, "Account is restricted.")

            raw_session_token, csrf_token = _create_session(
                cur,
                user_id=row["id"],
                user_agent=request.headers.get("user-agent"),
                client_ip=client_ip,
                settings=settings,
            )
        conn.commit()

    _set_auth_cookies(
        response,
        raw_session_token=raw_session_token,
        csrf_token=csrf_token,
        settings=settings,
    )
    return AuthUserResponse(
        user=AuthUserSummary(
            id=row["id"],
            email=row["email"],
            nickname=row["nickname"],
            email_verified=bool(row["email_verified"]),
        )
    )


@router.post(
    "/logout",
    status_code=204,
    summary="Revoke the current session",
    responses=error_responses(401, 403, 429),
)
def logout(
    actor: Annotated[Actor, Depends(require_member_write_allow_restricted)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sessions SET revoked_at = now() WHERE id = %(session_id)s AND revoked_at IS NULL",
                {"session_id": actor.session_id},
            )
        conn.commit()

    resp = Response(status_code=204)
    _clear_auth_cookies(resp, settings)
    return resp


@router.get(
    "/me",
    status_code=200,
    response_model=MeResponse,
    summary="Get current authenticated user",
    responses=error_responses(401, 429),
)
def get_me(
    response: Response,
    actor: Annotated[Actor, Depends(require_member_allow_restricted)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> MeResponse:
    csrf_token = compute_csrf_token(
        str(actor.session_id),
        actor.session_token_hash,
        settings.secret_key,
    )
    response.headers["X-CSRF-Token"] = csrf_token
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=settings.session_ttl_days * 24 * 60 * 60,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    mfa_verified = policy.is_mfa_session_fresh(
        actor,
        mod_ttl_hours=settings.mfa_mod_ttl_hours,
        admin_ttl_minutes=settings.mfa_admin_ttl_minutes,
    )
    return MeResponse(
        id=actor.user_id,
        email=actor.email,
        nickname=actor.nickname,
        role=UserRole(actor.role),
        email_verified=actor.email_verified,
        status=UserStatus(actor.status),
        mfa_enabled=actor.mfa_enabled,
        mfa_verified=mfa_verified,
    )


@router.post(
    "/verify-email",
    status_code=204,
    summary="Verify email using a one-time token",
    responses=error_responses(
        400,
        descriptions={400: "VALIDATION_ERROR or TOKEN_INVALID_OR_EXPIRED"},
    ),
)
def verify_email(
    body: VerifyEmailRequest,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Response:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    rate_limiter.check(f"verify_email:{ip_digest}", *RATE_LIMIT_PUBLIC_TOKEN)
    token_digest = hash_token(body.token)
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT t.id AS token_id, t.user_id
                FROM auth_tokens t
                JOIN users u ON u.id = t.user_id
                WHERE t.token_hash = %(token_hash)s
                  AND t.type = 'email_verify'
                  AND t.used_at IS NULL
                  AND t.expires_at > %(now)s
                  AND u.status <> 'deleted'
                FOR UPDATE OF t
                """,
                {"token_hash": token_digest, "now": now},
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(400, ErrorCode.TOKEN_INVALID_OR_EXPIRED, "Verification token is invalid or expired.")

            cur.execute(
                "UPDATE auth_tokens SET used_at = now() WHERE id = %(token_id)s",
                {"token_id": row["token_id"]},
            )
            cur.execute(
                """
                UPDATE users
                SET email_verified_at = COALESCE(email_verified_at, now())
                WHERE id = %(user_id)s
                """,
                {"user_id": row["user_id"]},
            )
        conn.commit()
    return Response(status_code=204)


@router.post(
    "/resend-verification",
    status_code=202,
    response_model=AcceptedResponse,
    summary="Resend email verification token",
    responses=error_responses(401, 403, 429),
)
def resend_verification(
    actor: Annotated[Actor, Depends(require_active_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    email_sender: Annotated[EmailSender, Depends(get_email_sender)],
) -> AcceptedResponse:
    rate_limiter.check(f"resend_verify:{actor.user_id}", *RATE_LIMIT_RESEND_VERIFICATION)

    if not actor.email_verified:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE auth_tokens
                    SET used_at = now()
                    WHERE user_id = %(user_id)s AND type = 'email_verify' AND used_at IS NULL
                    """,
                    {"user_id": actor.user_id},
                )
                raw_token = _create_auth_token(
                    cur,
                    user_id=actor.user_id,
                    token_type="email_verify",
                    ttl_hours=settings.email_verify_ttl_hours,
                )
            conn.commit()
        email_sender.send_verification_email(actor.email, raw_token)

    return AcceptedResponse(status="accepted")


@router.post(
    "/forgot-password",
    status_code=202,
    response_model=AcceptedResponse,
    summary="Request a password reset email (always returns 202)",
    responses=error_responses(400, 429),
)
def forgot_password(
    body: ForgotPasswordRequest,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    email_sender: Annotated[EmailSender, Depends(get_email_sender)],
) -> AcceptedResponse:
    email_digest = hash_identifier("forgot_pw", str(body.email), settings.secret_key)
    rate_limiter.check(f"forgot_pw:{email_digest}", *RATE_LIMIT_FORGOT_PASSWORD)

    raw_token: str | None = None
    target_email: str | None = None
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, email FROM users
                WHERE email = %(email)s AND status = 'active'
                """,
                {"email": str(body.email).strip()},
            )
            row = cur.fetchone()
            if row is not None:
                raw_token = _create_auth_token(
                    cur,
                    user_id=row["id"],
                    token_type="password_reset",
                    ttl_hours=settings.password_reset_ttl_hours,
                )
                target_email = row["email"]
        conn.commit()

    if raw_token is not None and target_email is not None:
        email_sender.send_password_reset_email(target_email, raw_token)

    return AcceptedResponse(status="accepted")


@router.post(
    "/reset-password",
    status_code=204,
    summary="Reset password with a valid reset token",
    responses=error_responses(
        400,
        descriptions={400: "VALIDATION_ERROR or TOKEN_INVALID_OR_EXPIRED"},
    ),
)
def reset_password(
    body: ResetPasswordRequest,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Response:
    ip_digest = hash_ip(get_client_ip(request), settings.secret_key)
    rate_limiter.check(f"reset_pw:{ip_digest}", *RATE_LIMIT_PUBLIC_TOKEN)
    token_digest = hash_token(body.token)
    new_pw_hash = hash_password(body.new_password)
    now = request.app.state.clock.now()

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT t.id AS token_id, t.user_id
                FROM auth_tokens t
                JOIN users u ON u.id = t.user_id
                WHERE t.token_hash = %(token_hash)s
                  AND t.type = 'password_reset'
                  AND t.used_at IS NULL
                  AND t.expires_at > %(now)s
                  AND u.status <> 'deleted'
                FOR UPDATE OF t
                """,
                {"token_hash": token_digest, "now": now},
            )
            row = cur.fetchone()
            if row is None:
                raise AppError(400, ErrorCode.TOKEN_INVALID_OR_EXPIRED, "Reset token is invalid or expired.")

            cur.execute(
                "UPDATE users SET password_hash = %(password_hash)s WHERE id = %(user_id)s",
                {"password_hash": new_pw_hash, "user_id": row["user_id"]},
            )
            cur.execute(
                "UPDATE auth_tokens SET used_at = now() WHERE id = %(token_id)s",
                {"token_id": row["token_id"]},
            )
            cur.execute(
                "UPDATE sessions SET revoked_at = now() WHERE user_id = %(user_id)s AND revoked_at IS NULL",
                {"user_id": row["user_id"]},
            )
        conn.commit()
    return Response(status_code=204)


@router.get(
    "/sessions",
    status_code=200,
    response_model=SessionListResponse,
    summary="List active sessions for the current user",
    responses=error_responses(401, 403, 429),
)
def list_sessions(
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> SessionListResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, user_agent, created_at, last_seen_at
                FROM sessions
                WHERE user_id = %(user_id)s
                  AND revoked_at IS NULL
                  AND expires_at > now()
                ORDER BY created_at DESC
                """,
                {"user_id": actor.user_id},
            )
            rows = cur.fetchall()

    return SessionListResponse(
        items=[
            SessionItem(
                id=row["id"],
                user_agent=row["user_agent"],
                created_at=row["created_at"],
                last_seen_at=row["last_seen_at"],
                current=(row["id"] == actor.session_id),
            )
            for row in rows
        ]
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=204,
    summary="Revoke one of the current user's sessions",
    responses=error_responses(401, 403, 404, 429),
)
def revoke_session(
    session_id: UUID,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Response:
    with db.connection() as conn:
        with conn.cursor() as cur:
            policy.authorize_session_owner(cur, actor, session_id)
            cur.execute(
                "UPDATE sessions SET revoked_at = now() WHERE id = %(session_id)s",
                {"session_id": session_id},
            )
        conn.commit()

    resp = Response(status_code=204)
    if session_id == actor.session_id:
        _clear_auth_cookies(resp, settings)
    return resp


@router.delete(
    "/me",
    status_code=202,
    response_model=AcceptedResponse,
    summary="Soft-delete the current user's account",
    responses=error_responses(400, 401, 403, 429),
)
def delete_me(
    body: DeleteAccountRequest,
    response: Response,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> AcceptedResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT password_hash FROM users WHERE id = %(user_id)s FOR UPDATE",
                {"user_id": actor.user_id},
            )
            row = cur.fetchone()
            if row is None or not verify_password(row["password_hash"], body.password):
                raise AppError(401, ErrorCode.INVALID_CREDENTIALS, "Invalid password.")

            apply_immediate_account_deletion_effects(cur, actor.user_id)
            enqueue_anonymize_user_job(cur, actor.user_id)
        conn.commit()

    _clear_auth_cookies(response, settings)
    return AcceptedResponse(status="accepted")


def _ensure_demo_account(cur, *, email: str, nickname: str, password_hash: str) -> dict:
    cur.execute(
        """
        SELECT u.id, u.email, pr.nickname, (u.email_verified_at IS NOT NULL) AS email_verified
        FROM users u
        JOIN profiles pr ON pr.user_id = u.id
        WHERE u.email = %(email)s AND u.status = 'active'
        """,
        {"email": email},
    )
    existing = cur.fetchone()
    if existing is not None:
        return dict(existing)

    cur.execute(
        """
        INSERT INTO users (
            email, password_hash, role, status, email_verified_at,
            confirmed_18_at, terms_version, terms_accepted_at
        )
        VALUES (
            %(email)s, %(pw)s, 'member', 'active', now(),
            now(), 'demo-v1', now()
        )
        RETURNING id, email
        """,
        {"email": email, "pw": password_hash},
    )
    u_row = cur.fetchone()
    cur.execute(
        """
        INSERT INTO profiles (user_id, nickname)
        VALUES (%(uid)s, %(nick)s)
        ON CONFLICT (user_id) DO NOTHING
        """,
        {"uid": u_row["id"], "nick": nickname},
    )
    return {
        "id": u_row["id"],
        "email": u_row["email"],
        "nickname": nickname,
        "email_verified": True,
    }


@router.get(
    "/demo-status",
    status_code=200,
    response_model=DemoStatusResponse,
    summary="Report whether non-production portfolio DEMO_MODE quick-login is enabled",
)
def get_demo_status(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DemoStatusResponse:
    return DemoStatusResponse(demo_mode=bool(settings.demo_mode and settings.app_env != "production"))


@router.post(
    "/demo-login",
    status_code=200,
    response_model=AuthUserResponse,
    summary="One-click portfolio demo login (strictly disabled in production & when DEMO_MODE=false)",
    responses=error_responses(404, 429),
)
def demo_login(
    request: Request,
    response: Response,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> AuthUserResponse:
    if not settings.demo_mode or settings.app_env == "production":
        raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

    client_ip = get_client_ip(request)
    ip_digest = hash_ip(client_ip, settings.secret_key)
    rate_limiter.check(f"demo_login:{ip_digest}", *RATE_LIMIT_LOGIN)

    now = request.app.state.clock.now()
    night_date = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    ).night_date

    demo_pw_hash = hash_password(generate_token(24))
    with db.connection() as conn:
        with conn.cursor() as cur:
            member = _ensure_demo_account(
                cur,
                email="demo@afterhours.example",
                nickname="dem_demo",
                password_hash=demo_pw_hash,
            )
            stranger = _ensure_demo_account(
                cur,
                email="demo.stranger@afterhours.example",
                nickname="nguoi_la_dem",
                password_hash=demo_pw_hash,
            )

            # Seed sample lit window, Unsent Letter, and waiting Blind Door idempotently for rich demo UX.
            cur.execute(
                """
                INSERT INTO night_checkins (user_id, night_date, mood, checked_in_at, updated_at)
                VALUES (%(uid)s, %(nd)s, 'nostalgic', %(now)s, %(now)s)
                ON CONFLICT (user_id, night_date) DO NOTHING
                """,
                {"uid": stranger["id"], "nd": night_date, "now": now},
            )
            cur.execute(
                """
                SELECT 1 FROM posts
                WHERE user_id = %(uid)s AND unsent_recipient IS NOT NULL AND status = 'published'
                LIMIT 1
                """,
                {"uid": stranger["id"]},
            )
            if cur.fetchone() is None:
                cur.execute(
                    """
                    INSERT INTO posts (
                        user_id, type, content, is_anonymous, unsent_recipient,
                        allow_proxy_reply, status, published_at, created_at
                    )
                    VALUES (
                        %(uid)s, 'letter', %(content)s, true, 'ex_lover',
                        true, 'published', %(now)s, %(now)s
                    )
                    """,
                    {
                        "uid": stranger["id"],
                        "content": (
                            "Mình vẫn nhớ góc quán nhỏ mỗi tối mưa hai đứa hay ngồi. "
                            "Không phải để quay lại, chỉ mong sau ngần ấy thời gian, giờ bạn đã ngủ ngon hơn."
                        ),
                        "now": now,
                    },
                )

            cur.execute(
                """
                SELECT 1 FROM blind_door_sessions
                WHERE user_a = %(uid)s AND mood_tag = 'sleepless' AND status = 'waiting_match'
                LIMIT 1
                """,
                {"uid": stranger["id"]},
            )
            if cur.fetchone() is None:
                cur.execute(
                    """
                    INSERT INTO blind_door_sessions (
                        mood_tag, prompt_set_key, user_a, status, current_round,
                        expires_at, created_at, updated_at
                    )
                    VALUES (
                        'sleepless', 'journey_sleepless_v1', %(uid)s, 'waiting_match', 1,
                        %(exp)s, %(now)s, %(now)s
                    )
                    RETURNING id
                    """,
                    {
                        "uid": stranger["id"],
                        "exp": now + timedelta(hours=settings.door_session_ttl_hours),
                        "now": now,
                    },
                )
                sid = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO blind_door_answers (session_id, round_no, user_id, content, status, created_at)
                    VALUES (%(sid)s, 1, %(uid)s, %(content)s, 'published', %(now)s)
                    """,
                    {
                        "sid": sid,
                        "uid": stranger["id"],
                        "content": "Đêm nay trời mát quá nhưng đầu óc cứ nghĩ mãi về mấy kế hoạch còn dang dở nên chưa chợp mắt được.",
                        "now": now,
                    },
                )

            raw_session_token, csrf_token = _create_session(
                cur,
                user_id=member["id"],
                user_agent=request.headers.get("user-agent"),
                client_ip=client_ip,
                settings=settings,
            )
        conn.commit()

    _set_auth_cookies(
        response,
        raw_session_token=raw_session_token,
        csrf_token=csrf_token,
        settings=settings,
    )
    return AuthUserResponse(
        user=AuthUserSummary(
            id=member["id"],
            email=member["email"],
            nickname=member["nickname"],
            email_verified=bool(member["email_verified"]),
        )
    )

