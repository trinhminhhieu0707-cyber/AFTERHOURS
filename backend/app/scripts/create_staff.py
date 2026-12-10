"""CLI script to provision production moderator/admin staff accounts.

- Refuses to run if MFA_ENCRYPTION_KEY is missing or invalid.
- Creates account with email_verified_at = now() and mfa_enabled = false
  (staff must complete /api/v1/auth/mfa/setup + /confirm on first login).
- Writes an audit_logs entry in the same transaction.
"""
from __future__ import annotations

import argparse
import getpass
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.audit import write_audit_log
from app.core.mfa import resolve_mfa_key
from app.core.security import hash_password

STAFF_ROLES = ("moderator", "admin")


def create_staff_account(
    database_url: str,
    *,
    email: str,
    nickname: str,
    role: str,
    password: str,
    mfa_encryption_key: str,
    app_env: str = "production",
    terms_version: str = "v1-staff",
) -> UUID:
    if role not in STAFF_ROLES:
        raise ValueError(f"role must be one of {STAFF_ROLES}")
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")

    # Explicitly require MFA_ENCRYPTION_KEY before provisioning staff accounts.
    resolve_mfa_key(mfa_encryption_key, app_env=app_env, require_explicit=True)

    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO users (
                    email, password_hash, role, status,
                    confirmed_18_at, terms_version, terms_accepted_at,
                    email_verified_at, mfa_enabled
                )
                VALUES (
                    %(email)s, %(password_hash)s, %(role)s::user_role, 'active',
                    now(), %(terms_version)s, now(),
                    now(), false
                )
                RETURNING id
                """,
                {
                    "email": email.strip(),
                    "password_hash": hash_password(password),
                    "role": role,
                    "terms_version": terms_version,
                },
            )
            user_id: UUID = cur.fetchone()["id"]
            cur.execute(
                "INSERT INTO profiles (user_id, nickname) VALUES (%(uid)s, %(nickname)s)",
                {"uid": user_id, "nickname": nickname.strip()},
            )
            write_audit_log(
                cur,
                actor_id=None,
                action="admin.create_staff",
                resource_type="user",
                resource_id=user_id,
                metadata={"role": role, "source": "cli.create_staff"},
            )
        conn.commit()
    return user_id


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a moderator or admin staff account.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--nickname", required=True)
    parser.add_argument("--role", required=True, choices=STAFF_ROLES)
    parser.add_argument("--password", default=None, help="Optional password (prompts securely if omitted).")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    settings = get_settings()
    password = args.password or getpass.getpass("Staff password (>=10 chars): ")
    dsn = args.database_url or settings.database_url

    user_id = create_staff_account(
        dsn,
        email=args.email,
        nickname=args.nickname,
        role=args.role,
        password=password,
        mfa_encryption_key=settings.mfa_encryption_key,
        app_env=settings.app_env,
    )
    print(f"Created {args.role} account user_id={user_id} (mfa_enabled=false; setup MFA on first login).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

