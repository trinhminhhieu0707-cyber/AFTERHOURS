"""CLI tool for admins to issue a one-time password reset token during closed beta.

Usage:
    PYTHONPATH=backend python -m app.scripts.issue_reset_token --as <admin_email> --email <user_email>

Security guarantees:
- Strictly requires an active `admin` account.
- Admin NEVER sees or sets the user's password.
- Generates a random token, stores ONLY its SHA-256 hash in `auth_tokens` (type='password_reset'),
  with a strict 1-hour expiry, and prints the raw token ONCE.
- User completes reset via existing `POST /api/v1/auth/reset-password`, which sets the new password,
  marks the token used, and revokes ALL active sessions.
- Records `audit_logs` (`admin.issue_reset_token`, `via='cli'`) WITHOUT storing the token.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from app.config import get_settings
from app.core.audit import write_audit_log
from app.core.security import generate_token, hash_token
from app.db.pool import Database
from app.scripts.invites import require_active_admin_id

RESET_TOKEN_TTL_HOURS = 1


def issue_password_reset_token(
    db: Database,
    *,
    admin_email: str,
    target_email: str,
    now: datetime | None = None,
    output_fn: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Issue a 1-hour single-use password_reset token for an active user and log audit."""
    admin_id = require_active_admin_id(db, admin_email)
    ts = now or datetime.now(timezone.utc)
    expires_at = ts + timedelta(hours=RESET_TOKEN_TTL_HOURS)

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, email, status::text AS status
                FROM users
                WHERE email = %(email)s
                """,
                {"email": target_email.strip()},
            )
            row = cur.fetchone()
            if row is None or row["status"] == "deleted":
                raise LookupError("Target user not found or deleted.")
            if row["status"] != "active":
                raise ValueError(f"Cannot issue reset token for user with status '{row['status']}'.")

            target_user_id = row["id"]

            # Invalidate any previously issued unused password_reset tokens for this user.
            cur.execute(
                """
                UPDATE auth_tokens
                SET used_at = %(now)s
                WHERE user_id = %(uid)s AND type = 'password_reset' AND used_at IS NULL
                """,
                {"uid": target_user_id, "now": ts},
            )

            raw_token = generate_token()
            token_digest = hash_token(raw_token)
            cur.execute(
                """
                INSERT INTO auth_tokens (user_id, type, token_hash, expires_at, created_at)
                VALUES (%(uid)s, 'password_reset'::auth_token_type, %(token_hash)s, %(expires_at)s, %(now)s)
                RETURNING id
                """,
                {
                    "uid": target_user_id,
                    "token_hash": token_digest,
                    "expires_at": expires_at,
                    "now": ts,
                },
            )
            token_id = cur.fetchone()["id"]

            write_audit_log(
                cur,
                actor_id=admin_id,
                action="admin.issue_reset_token",
                resource_type="user",
                resource_id=target_user_id,
                metadata={"ttl_hours": RESET_TOKEN_TTL_HOURS, "via": "cli"},
            )
        conn.commit()

    output_fn(f"Đã cấp token đặt lại mật khẩu cho tài khoản {str(target_user_id)[:8]} (hết hạn lúc {expires_at.isoformat()}).")
    output_fn("LƯU Ý: Token chỉ hiển thị MỘT LẦN, dùng với POST /api/v1/auth/reset-password (mọi phiên cũ sẽ bị thu hồi).")
    output_fn(f"  RESET_TOKEN={raw_token}")
    return {
        "token_id": token_id,
        "user_id": target_user_id,
        "token": raw_token,
        "expires_at": expires_at,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Issue a 1-hour password reset token for a user without setting their password (admin only).",
    )
    parser.add_argument("--as", dest="admin_email", required=True, help="Active admin email.")
    parser.add_argument("--email", dest="target_email", required=True, help="Target user email.")
    parser.add_argument("--database-url", default=None, help="Override DATABASE_URL.")

    args = parser.parse_args(argv)
    settings = get_settings()
    db = Database(args.database_url or settings.database_url)
    db.open()
    try:
        issue_password_reset_token(
            db,
            admin_email=args.admin_email,
            target_email=args.target_email,
        )
    except (PermissionError, LookupError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

