"""Development seed script for manual API testing via Swagger UI (/docs).

Creates sample member, moderator, and admin accounts idempotently, including
pre-confirmed dev TOTP secrets for moderator/admin.
Refuses to run when APP_ENV=production.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.core.mfa import CURRENT_KEY_VERSION, encrypt_totp_secret, resolve_mfa_key
from app.core.security import hash_password


@dataclass(frozen=True)
class SeedAccount:
    email: str
    password: str
    nickname: str
    role: str
    mfa_enabled: bool = False
    dev_totp_secret: str | None = None


DEV_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        email="member@afterhours.example",
        password="DevMemberPassword123!",
        nickname="member_dev",
        role="member",
        mfa_enabled=False,
    ),
    SeedAccount(
        email="member2@afterhours.example",
        password="DevMember2Password123!",
        nickname="member2_dev",
        role="member",
        mfa_enabled=False,
    ),
    SeedAccount(
        email="mod@afterhours.example",
        password="DevModeratorPassword123!",
        nickname="moderator_dev",
        role="moderator",
        mfa_enabled=True,
        dev_totp_secret="JBSWY3DPEHPK3PXP",
    ),
    SeedAccount(
        email="admin@afterhours.example",
        password="DevAdminPassword123!",
        nickname="admin_dev",
        role="admin",
        mfa_enabled=True,
        dev_totp_secret="JBSWY3DPEHPK3PXQ",
    ),
)

DEV_TERMS_VERSION = "v1-dev"


def seed_dev_accounts(
    database_url: str,
    app_env: str = "development",
    mfa_encryption_key: str = "",
) -> list[dict[str, str]]:
    """Create dev accounts if they do not already exist. Returns summary of accounts."""
    if app_env == "production":
        raise RuntimeError("Refusing to run dev seed script in production environment.")

    mfa_key = resolve_mfa_key(mfa_encryption_key, app_env=app_env)
    summary: list[dict[str, str]] = []
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            for acc in DEV_ACCOUNTS:
                cur.execute(
                    "SELECT id FROM users WHERE email = %(email)s",
                    {"email": acc.email},
                )
                existing = cur.fetchone()
                if existing is not None:
                    user_id = existing["id"]
                    status_label = "already_exists"
                else:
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
                            now(), %(mfa_enabled)s
                        )
                        RETURNING id
                        """,
                        {
                            "email": acc.email,
                            "password_hash": hash_password(acc.password),
                            "role": acc.role,
                            "terms_version": DEV_TERMS_VERSION,
                            "mfa_enabled": acc.mfa_enabled,
                        },
                    )
                    user_id = cur.fetchone()["id"]
                    cur.execute(
                        """
                        INSERT INTO profiles (user_id, nickname)
                        VALUES (%(user_id)s, %(nickname)s)
                        """,
                        {"user_id": user_id, "nickname": acc.nickname},
                    )
                    status_label = "created"

                if acc.mfa_enabled and acc.dev_totp_secret:
                    enc = encrypt_totp_secret(
                        acc.dev_totp_secret,
                        user_id=user_id,
                        key=mfa_key,
                        key_version=CURRENT_KEY_VERSION,
                    )
                    cur.execute(
                        """
                        INSERT INTO user_mfa (
                            user_id, secret_ciphertext, secret_nonce, key_version, confirmed_at
                        )
                        VALUES (%(uid)s, %(ct)s, %(nonce)s, %(kv)s, now())
                        ON CONFLICT (user_id) DO NOTHING
                        """,
                        {
                            "uid": user_id,
                            "ct": enc.ciphertext,
                            "nonce": enc.nonce,
                            "kv": enc.key_version,
                        },
                    )

                entry: dict[str, str] = {
                    "email": acc.email,
                    "nickname": acc.nickname,
                    "role": acc.role,
                    "status": status_label,
                }
                if status_label == "created":
                    entry["password"] = acc.password
                if acc.dev_totp_secret:
                    entry["dev_totp_secret"] = acc.dev_totp_secret
                summary.append(entry)
        conn.commit()
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed AFTERHOURS dev accounts (non-production only).")
    parser.add_argument("--database-url", default=None, help="PostgreSQL URL (defaults to DATABASE_URL).")
    args = parser.parse_args(argv)

    settings = get_settings()
    dsn = args.database_url or settings.database_url
    results = seed_dev_accounts(
        dsn,
        app_env=settings.app_env,
        mfa_encryption_key=settings.mfa_encryption_key,
    )
    for item in results:
        pw_info = f" password={item['password']}" if "password" in item else ""
        totp_info = f" dev_totp_secret={item['dev_totp_secret']}" if "dev_totp_secret" in item else ""
        print(f"[{item['status']}] role={item['role']} email={item['email']} nickname={item['nickname']}{pw_info}{totp_info}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
