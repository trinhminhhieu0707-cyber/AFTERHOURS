"""Pytest fixtures backed by a real PostgreSQL + pgvector test database."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from app.config import Settings
from app.db.migrate import run_migrations
from app.main import create_app

DEFAULT_TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://afterhours:afterhours_dev_pw@localhost:5432/afterhours_test",
)


def _ensure_test_database_exists(test_dsn: str) -> None:
    parsed = urlparse(test_dsn)
    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise ValueError("TEST_DATABASE_URL must include a database name")
    admin_dsn = urlunparse(parsed._replace(path="/postgres"))
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %(name)s", {"name": db_name})
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{db_name}"')


@dataclass
class CaptureEmailSender:
    verifications: list[tuple[str, str]] = field(default_factory=list)
    password_resets: list[tuple[str, str]] = field(default_factory=list)

    def send_verification_email(self, email: str, token: str) -> None:
        self.verifications.append((email.lower(), token))

    def send_password_reset_email(self, email: str, token: str) -> None:
        self.password_resets.append((email.lower(), token))

    def latest_verification_token(self, email: str) -> str:
        target = email.lower()
        for em, tok in reversed(self.verifications):
            if em == target:
                return tok
        raise AssertionError(f"No verification token captured for {email}")

    def latest_reset_token(self, email: str) -> str:
        target = email.lower()
        for em, tok in reversed(self.password_resets):
            if em == target:
                return tok
        raise AssertionError(f"No password reset token captured for {email}")


@pytest.fixture(scope="session")
def test_db_url() -> str:
    _ensure_test_database_exists(DEFAULT_TEST_DB_URL)
    run_migrations(DEFAULT_TEST_DB_URL)
    return DEFAULT_TEST_DB_URL


@pytest.fixture(autouse=True)
def clean_db(test_db_url: str):
    """Clean mutable tables between tests while preserving migrations and seeded topics."""
    with psycopg.connect(test_db_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "TRUNCATE TABLE users, invite_codes, daily_bottles, unsent_pickups, night_checkins, blind_door_sessions, blind_door_answers, time_capsules, rate_limits, audit_logs, events, jobs CASCADE"
            )
    yield


@pytest.fixture
def email_sender() -> CaptureEmailSender:
    return CaptureEmailSender()


@pytest.fixture
def make_settings(test_db_url: str) -> Callable[..., Settings]:
    def _factory(**overrides) -> Settings:
        base = {
            "app_env": "test",
            "DATABASE_URL": test_db_url,
            "TEST_DATABASE_URL": test_db_url,
            "SECRET_KEY": "test-secret-key-at-least-32-bytes-long",
            "COOKIE_SECURE": False,
            "RATE_LIMIT_ENABLED": True,
            "SAFETY_DEV_STUB": True,
        }
        base.update(overrides)
        return Settings(_env_file=None, **base)

    return _factory


@pytest.fixture
def app(make_settings, email_sender: CaptureEmailSender):
    return create_app(make_settings(), email_sender=email_sender)


@pytest.fixture
def client(app):
    with TestClient(app) as tc:
        yield tc


@pytest.fixture
def make_client(app) -> Callable[[], TestClient]:
    """Create independent TestClient instances with separate cookie jars sharing one app."""
    clients: list[TestClient] = []

    def _factory() -> TestClient:
        tc = TestClient(app)
        tc.__enter__()
        clients.append(tc)
        return tc

    yield _factory

    for tc in reversed(clients):
        tc.__exit__(None, None, None)


def register_user(
    tc: TestClient,
    email_sender: CaptureEmailSender,
    *,
    email: str,
    nickname: str,
    password: str = "StrongPassword123!",
    verify: bool = True,
    terms_version: str = "v1",
) -> tuple[dict, str]:
    resp = tc.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "nickname": nickname,
            "confirm_18": True,
            "terms_version": terms_version,
        },
    )
    assert resp.status_code == 201, resp.text
    csrf = resp.headers["X-CSRF-Token"]
    user = resp.json()["user"]
    if verify:
        token = email_sender.latest_verification_token(email)
        v_resp = tc.post("/api/v1/auth/verify-email", json={"token": token})
        assert v_resp.status_code == 204, v_resp.text
        user["email_verified"] = True
    return user, csrf


def db_execute(test_db_url: str, sql: str, params: dict | None = None):
    with psycopg.connect(test_db_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or {})
            result = cur.fetchall() if cur.description else None
        conn.commit()
    return result


def insert_similar_impression(
    test_db_url: str,
    *,
    viewer_id: str | UUID,
    source_post_id: str | UUID,
    recommended_post_id: str | UUID,
    rank: int = 1,
    score: float = 0.85,
) -> UUID:
    rows = db_execute(
        test_db_url,
        """
        INSERT INTO similar_impressions (user_id, source_post_id, recommended_post_id, rank, score, model_name)
        VALUES (%(viewer_id)s, %(source_post_id)s, %(recommended_post_id)s, %(rank)s, %(score)s, 'test-model')
        RETURNING id
        """,
        {
            "viewer_id": viewer_id,
            "source_post_id": source_post_id,
            "recommended_post_id": recommended_post_id,
            "rank": rank,
            "score": score,
        },
    )
    return rows[0]["id"]


def insert_thread_and_message(
    test_db_url: str,
    *,
    post_id: str | UUID,
    initiator_id: str | UUID,
    author_id: str | UUID,
    thread_status: str = "pending",
    sender_id: str | UUID | None = None,
    msg_status: str = "scheduled",
    seq: int = 1,
    content: str = "A quiet letter reply.",
) -> tuple[UUID, UUID]:
    t_rows = db_execute(
        test_db_url,
        """
        INSERT INTO letter_threads (post_id, initiator_id, author_id, status)
        VALUES (%(post_id)s, %(initiator_id)s, %(author_id)s, %(status)s::thread_status)
        RETURNING id
        """,
        {
            "post_id": post_id,
            "initiator_id": initiator_id,
            "author_id": author_id,
            "status": thread_status,
        },
    )
    thread_id = t_rows[0]["id"]
    now = datetime.now(timezone.utc)
    delivered_at = now if msg_status == "delivered" else None
    deliver_at = now - timedelta(minutes=5) if msg_status == "delivered" else now + timedelta(minutes=90)
    m_rows = db_execute(
        test_db_url,
        """
        INSERT INTO letter_messages (thread_id, sender_id, seq, content, status, deliver_at, delivered_at)
        VALUES (%(thread_id)s, %(sender_id)s, %(seq)s, %(content)s, %(status)s::message_status, %(deliver_at)s, %(delivered_at)s)
        RETURNING id
        """,
        {
            "thread_id": thread_id,
            "sender_id": sender_id or initiator_id,
            "seq": seq,
            "content": content,
            "status": msg_status,
            "deliver_at": deliver_at,
            "delivered_at": delivered_at,
        },
    )
    return thread_id, m_rows[0]["id"]


def insert_post_with_status(
    test_db_url: str,
    *,
    user_id: str | UUID,
    status: str,
    content: str = "Direct DB post",
    is_anonymous: bool = True,
    post_type: str = "story",
) -> UUID:
    now = datetime.now(timezone.utc)
    published_at = now if status == "published" else None
    removed_at = now if status == "removed" else None
    rows = db_execute(
        test_db_url,
        """
        INSERT INTO posts (user_id, type, content, is_anonymous, status, published_at, removed_at)
        VALUES (%(user_id)s, %(type)s::post_type, %(content)s, %(is_anonymous)s, %(status)s::post_status, %(published_at)s, %(removed_at)s)
        RETURNING id
        """,
        {
            "user_id": user_id,
            "type": post_type,
            "content": content,
            "is_anonymous": is_anonymous,
            "status": status,
            "published_at": published_at,
            "removed_at": removed_at,
        },
    )
    return rows[0]["id"]

