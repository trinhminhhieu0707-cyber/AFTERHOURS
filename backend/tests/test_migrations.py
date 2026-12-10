"""Tests for sequential SQL migration runner and dev account seeding."""
from __future__ import annotations

import pytest

from app.db.migrate import run_migrations
from app.scripts.seed_dev import DEV_ACCOUNTS, seed_dev_accounts
from tests.conftest import db_execute


def test_migrations_applied_and_idempotent(test_db_url: str):
    # Second run must apply nothing and succeed cleanly.
    applied_again = run_migrations(test_db_url)
    assert applied_again == []

    mig_rows = db_execute(test_db_url, "SELECT filename FROM schema_migrations ORDER BY filename")
    assert [r["filename"] for r in mig_rows] == [
        "001_init.sql",
        "002_api_additions.sql",
        "003_mfa.sql",
        "004_closed_beta_invites.sql",
        "005_experience_enhancements.sql",
        "006_flagship_night_post_office.sql",
    ]

    topic_rows = db_execute(test_db_url, "SELECT slug FROM topics ORDER BY id")
    assert len(topic_rows) == 10
    assert "loneliness" in {r["slug"] for r in topic_rows}

    # Confirm 002 & 004 addition tables and columns exist (including idempotency_keys.status_code & users.invited_by_code_id).
    extra_cols = db_execute(
        test_db_url,
        """
        SELECT table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND (
              (table_name = 'letter_messages' AND column_name = 'read_at')
              OR (table_name = 'letter_threads' AND column_name = 'expires_at')
              OR (table_name = 'similar_impressions' AND column_name = 'feedback')
              OR (table_name = 'idempotency_keys' AND column_name = 'status_code')
              OR (table_name = 'users' AND column_name = 'invited_by_code_id')
              OR (table_name = 'invite_codes' AND column_name = 'code_hash')
          )
        """,
    )
    assert len(extra_cols) == 6
    sc_col = next(c for c in extra_cols if c["column_name"] == "status_code")
    assert sc_col["data_type"] == "smallint"
    assert sc_col["is_nullable"] == "NO"


def test_seed_dev_accounts_idempotent_and_blocked_in_production(test_db_url: str):
    with pytest.raises(RuntimeError, match="production"):
        seed_dev_accounts(test_db_url, app_env="production")

    first = seed_dev_accounts(test_db_url, app_env="development")
    assert len(first) == len(DEV_ACCOUNTS)
    assert all(item["status"] == "created" for item in first)

    rows = db_execute(
        test_db_url,
        "SELECT email, role::text AS role, email_verified_at, mfa_enabled FROM users ORDER BY email",
    )
    by_email = {r["email"]: r for r in rows}
    assert by_email["member@afterhours.example"]["role"] == "member"
    assert by_email["mod@afterhours.example"]["role"] == "moderator"
    assert by_email["mod@afterhours.example"]["mfa_enabled"] is True
    assert by_email["admin@afterhours.example"]["role"] == "admin"
    assert by_email["admin@afterhours.example"]["mfa_enabled"] is True
    assert all(r["email_verified_at"] is not None for r in rows)

    # Every seeded dev email must be accepted by Pydantic LoginRequest (EmailStr)
    from app.schemas.auth import LoginRequest

    for acc in DEV_ACCOUNTS:
        req = LoginRequest(email=acc.email, password=acc.password)
        assert req.email == acc.email

    second = seed_dev_accounts(test_db_url, app_env="development")
    assert all(item["status"] == "already_exists" for item in second)

