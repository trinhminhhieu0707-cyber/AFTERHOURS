"""CLI script to reset MFA for a user who lost their authenticator device.

Usage:
    python -m app.scripts.reset_mfa <email>

Removes user_mfa, sets users.mfa_enabled=false, revokes all active sessions,
and writes an immutable audit_logs entry in the same transaction.
"""
from __future__ import annotations

import argparse
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.audit import write_audit_log


def reset_user_mfa(database_url: str, email: str) -> UUID:
    cleaned_email = email.strip()
    if not cleaned_email:
        raise ValueError("Email must not be empty.")

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id FROM users WHERE email = %(email)s FOR UPDATE",
                {"email": cleaned_email},
            )
            row = cur.fetchone()
            if row is None:
                raise LookupError(f"User not found: {cleaned_email}")
            user_id: UUID = row["id"]

            cur.execute("DELETE FROM user_mfa WHERE user_id = %(uid)s", {"uid": user_id})
            cur.execute("UPDATE users SET mfa_enabled = false WHERE id = %(uid)s", {"uid": user_id})
            cur.execute(
                """
                UPDATE sessions
                SET revoked_at = COALESCE(revoked_at, now()),
                    mfa_verified_at = NULL
                WHERE user_id = %(uid)s AND revoked_at IS NULL
                """,
                {"uid": user_id},
            )
            write_audit_log(
                cur,
                actor_id=None,
                action="auth.mfa_reset",
                resource_type="user",
                resource_id=user_id,
                metadata={"source": "cli.reset_mfa"},
            )
        conn.commit()
    return user_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reset MFA for a user who lost their TOTP device.")
    parser.add_argument("email", help="Account email address.")
    parser.add_argument("--database-url", default=None, help="PostgreSQL URL (defaults to DATABASE_URL).")
    args = parser.parse_args(argv)

    settings = get_settings()
    dsn = args.database_url or settings.database_url
    user_id = reset_user_mfa(dsn, args.email)
    print(f"MFA reset complete for user_id={user_id}; all sessions revoked and audit log recorded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

