"""FastAPI dependencies delegating ALL permission checks to PolicyService."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Request

from app.config import Settings
from app.core.email import EmailSender
from app.core.events import maybe_record_d7_return
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import RATE_LIMIT_SESSION_GENERAL, RateLimiter
from app.core.security import hash_token
from app.db.pool import Database


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_policy(request: Request) -> PolicyService:
    return request.app.state.policy


def get_rate_limiter(request: Request) -> RateLimiter:
    return request.app.state.rate_limiter


def get_email_sender(request: Request) -> EmailSender:
    return request.app.state.email_sender


def get_worker(request: Request):
    return request.app.state.worker


def get_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def load_optional_actor(
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Actor | None:
    """Resolve `ah_session` cookie into an Actor without applying route-level policy."""
    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token:
        return None

    token_hash = hash_token(raw_token)
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT s.id AS session_id,
                       s.token_hash AS session_token_hash,
                       s.mfa_verified_at,
                       u.id AS user_id,
                       u.email,
                       pr.nickname,
                       u.role::text AS role,
                       u.status::text AS status,
                       (u.email_verified_at IS NOT NULL) AS email_verified,
                       u.mfa_enabled
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                JOIN profiles pr ON pr.user_id = u.id
                WHERE s.token_hash = %(token_hash)s
                  AND s.revoked_at IS NULL
                  AND s.expires_at > now()
                """,
                {"token_hash": token_hash},
            )
            row = cur.fetchone()
            if row is None:
                return None

            cur.execute(
                "UPDATE sessions SET last_seen_at = now() WHERE id = %(session_id)s",
                {"session_id": row["session_id"]},
            )
            clock = getattr(request.app.state, "clock", None)
            if clock is not None and row["status"] == "active":
                maybe_record_d7_return(cur, user_id=row["user_id"], now=clock.now())
        conn.commit()

    return Actor(
        user_id=row["user_id"],
        email=row["email"],
        nickname=row["nickname"],
        role=row["role"],
        status=row["status"],
        email_verified=bool(row["email_verified"]),
        mfa_enabled=bool(row["mfa_enabled"]),
        session_id=row["session_id"],
        session_token_hash=row["session_token_hash"],
        mfa_verified_at=row["mfa_verified_at"],
    )


def _apply_session_rate_limit(actor: Actor, rate_limiter: RateLimiter) -> None:
    rate_limiter.check(f"session:{actor.session_id}", *RATE_LIMIT_SESSION_GENERAL)


def require_member_allow_restricted(
    actor: Annotated[Actor | None, Depends(load_optional_actor)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Actor:
    """Authenticated user, even if suspended/banned (only for /auth/me and /auth/logout)."""
    authed = policy.require_authenticated(actor, allow_restricted=True)
    _apply_session_rate_limit(authed, rate_limiter)
    return authed


def require_member_write_allow_restricted(
    actor: Annotated[Actor, Depends(require_member_allow_restricted)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Actor:
    """Authenticated write (with CSRF), even if suspended/banned (POST /auth/logout)."""
    policy.require_csrf(actor, x_csrf_token, settings.secret_key)
    return actor


def require_active_member(
    actor: Annotated[Actor | None, Depends(load_optional_actor)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> Actor:
    """`M`: active authenticated member (GET requests)."""
    active = policy.require_authenticated(actor, allow_restricted=False)
    _apply_session_rate_limit(active, rate_limiter)
    return active


def require_active_member_write(
    actor: Annotated[Actor, Depends(require_active_member)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Actor:
    """`M` write: active authenticated member + valid X-CSRF-Token."""
    policy.require_csrf(actor, x_csrf_token, settings.secret_key)
    return actor


def require_verified_member_write(
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
) -> Actor:
    """`M✓` write: active member + valid X-CSRF-Token + verified email."""
    return policy.require_email_verified(actor)


def require_moderator(
    actor: Annotated[Actor | None, Depends(load_optional_actor)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Actor:
    """`Mod`: moderator/admin with mfa_enabled=true and session MFA verified within 8h."""
    mod = policy.require_moderator(actor, mod_ttl_hours=settings.mfa_mod_ttl_hours)
    _apply_session_rate_limit(mod, rate_limiter)
    return mod


def require_moderator_write(
    actor: Annotated[Actor, Depends(require_moderator)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Actor:
    """`Mod` write: moderator/admin with fresh MFA (8h) + valid X-CSRF-Token."""
    policy.require_csrf(actor, x_csrf_token, settings.secret_key)
    return actor


def require_admin(
    actor: Annotated[Actor | None, Depends(load_optional_actor)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Actor:
    """`Admin`: admin with mfa_enabled=true and session MFA verified within 15m."""
    adm = policy.require_admin(actor, admin_ttl_minutes=settings.mfa_admin_ttl_minutes)
    _apply_session_rate_limit(adm, rate_limiter)
    return adm


def require_admin_write(
    actor: Annotated[Actor, Depends(require_admin)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
) -> Actor:
    """`Admin` write: admin with fresh MFA (15m) + valid X-CSRF-Token."""
    policy.require_csrf(actor, x_csrf_token, settings.secret_key)
    return actor
