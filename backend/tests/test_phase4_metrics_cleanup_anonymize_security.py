"""Phase 4 tests: events + GET /admin/metrics, SMTP EmailSender, cleanup job, account anonymization, and security hardening."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pyotp
import pytest
from fastapi.testclient import TestClient

from app.ai.similarity.embedding_providers import HashingProvider
from app.core.clock import ManualClock
from app.core.email import NoOpEmailSender, SmtpEmailSender, build_email_sender
from app.core.jobs import JOB_ANONYMIZE_USER, JOB_EMBED_POST
from app.main import create_app
from tests.conftest import CaptureEmailSender, db_execute, register_user


def _make_admin_with_mfa(tc: TestClient, email_sender: CaptureEmailSender, test_db_url: str, *, email: str, nickname: str):
    user, csrf = register_user(tc, email_sender, email=email, nickname=nickname, verify=True)
    db_execute(test_db_url, "UPDATE users SET role = 'admin' WHERE id = %(uid)s", {"uid": user["id"]})
    secret = tc.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    ).json()["secret"]
    assert (
        tc.post(
            "/api/v1/auth/mfa/confirm",
            json={"code": pyotp.TOTP(secret).now()},
            headers={"X-CSRF-Token": csrf},
        ).status_code
        == 204
    )
    return user, csrf


def test_events_no_content_and_admin_metrics_endpoint(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(SAFETY_DEV_STUB=True, SAFETY_INLINE_WORKER=True, RATE_LIMIT_ENABLED=False),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )

    tc_anon = TestClient(app)
    tc_anon.__enter__()
    tc_a = TestClient(app)
    tc_a.__enter__()
    tc_b = TestClient(app)
    tc_b.__enter__()
    tc_adm = TestClient(app)
    tc_adm.__enter__()
    try:
        # Unauth -> 401; regular member -> 403 FORBIDDEN.
        assert tc_anon.get("/api/v1/admin/metrics").status_code == 401

        user_a, csrf_a = register_user(tc_a, email_sender, email="ev_a@example.com", nickname="ev_a", verify=True)
        user_b, csrf_b = register_user(tc_b, email_sender, email="ev_b@example.com", nickname="ev_b", verify=True)
        assert tc_a.get("/api/v1/admin/metrics").json()["error"]["code"] == "FORBIDDEN"

        adm, _ = _make_admin_with_mfa(tc_adm, email_sender, test_db_url, email="ev_adm@example.com", nickname="ev_adm")

        # Align users.created_at with ManualClock initial time for deterministic D7 cohort test.
        db_execute(
            test_db_url,
            "UPDATE users SET created_at = %(ts)s WHERE id IN (%(a)s, %(b)s)",
            {"ts": clock.now(), "a": user_a["id"], "b": user_b["id"]},
        )

        # 1. story_created events (2 posts).
        secret_story_text = "Nội dung riêng tư tuyệt đối không được vào events."
        p_a = tc_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": secret_story_text, "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        p_b = tc_b.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Nội dung tương đồng với bài kia để test.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_b},
        ).json()
        # Run embed_post jobs for both posts.
        assert app.state.worker.run_once(job_types=(JOB_EMBED_POST,)) is True
        assert app.state.worker.run_once(job_types=(JOB_EMBED_POST,)) is True

        # 2. similar_shown event (1).
        sim = tc_a.get(f"/api/v1/posts/{p_a['id']}/similar").json()
        assert sim["status"] == "ready"

        # 3. resonance_clicked event (1).
        assert tc_a.post(f"/api/v1/posts/{p_b['id']}/resonance", headers={"X-CSRF-Token": csrf_a}).status_code == 201

        # 4. letter_sent (seq=1) + deliver + thread_continued (accept) + letter_sent (seq=2).
        secret_letter_text = "Nội dung thư riêng tư không bao giờ vào bảng events."
        tid = tc_a.post(
            f"/api/v1/posts/{p_b['id']}/threads",
            json={"content": secret_letter_text},
            headers={"X-CSRF-Token": csrf_a},
        ).json()["thread"]["id"]
        clock.advance(timedelta(minutes=121))
        app.state.worker.run_delivery_pass()
        assert tc_b.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_b}).status_code == 200
        assert (
            tc_b.post(
                f"/api/v1/threads/{tid}/messages",
                json={"content": "Reply letter #2"},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 201
        )

        # 5. Advance 8 days -> user_a returns (d7_return recorded once), user_b does NOT return.
        clock.advance(timedelta(days=8))
        assert tc_a.get("/api/v1/auth/me").status_code == 200
        assert tc_a.get("/api/v1/auth/me").status_code == 200  # idempotent: only 1 d7_return per user!

        # Verify NO event payload contains post or letter content, and d7_return has integer days_since_signup!
        ev_rows = db_execute(test_db_url, "SELECT event_type, payload FROM events")
        d7_rows = [r for r in ev_rows if r["event_type"] == "d7_return"]
        assert len(d7_rows) == 1
        assert isinstance(d7_rows[0]["payload"].get("days_since_signup"), int)
        assert d7_rows[0]["payload"]["days_since_signup"] >= 7
        for r in ev_rows:
            payload_text = str(r["payload"])
            assert secret_story_text not in payload_text
            assert secret_letter_text not in payload_text
            assert "content" not in r["payload"]

        # Refresh admin MFA verification for 15m window (clock advanced 8 days, DB now() is real time,
        # so admin session mfa_verified_at is still fresh; verify invalid date range -> 400).
        r_bad_range = tc_adm.get(
            "/api/v1/admin/metrics",
            params={
                "from": "2026-12-20T00:00:00Z",
                "to": "2026-12-01T00:00:00Z",
            },
        )
        assert r_bad_range.status_code == 400
        assert r_bad_range.json()["error"]["code"] == "VALIDATION_ERROR"

        m_resp = tc_adm.get(
            "/api/v1/admin/metrics",
            params={
                "from": "2026-12-01T00:00:00Z",
                "to": "2026-12-15T00:00:00Z",
            },
        )
        assert m_resp.status_code == 200
        m = m_resp.json()
        assert m["posts_created"] == 2
        assert m["similar_shown"] == 1
        assert m["resonance_clicked"] == 1
        assert m["resonance_rate"] == 1.0
        assert m["letters_sent"] == 2
        assert m["threads_started"] == 1
        assert m["thread_continued"] == 1
        assert m["thread_continue_rate"] == 1.0
        assert m["d7_eligible_users"] == 2
        assert m["d7_returned_users"] == 1
        assert m["d7_return"] == 0.5

        # Expire admin MFA (>15m) -> 403 MFA_REQUIRED.
        db_execute(
            test_db_url,
            "UPDATE sessions SET mfa_verified_at = now() - interval '20 minutes' WHERE user_id = %(uid)s",
            {"uid": adm["id"]},
        )
        assert tc_adm.get("/api/v1/admin/metrics").json()["error"]["code"] == "MFA_REQUIRED"
    finally:
        for tc in (tc_adm, tc_b, tc_a, tc_anon):
            tc.__exit__(None, None, None)


def test_email_sender_interface_smtp_and_production_guard(make_settings):
    # Production refuses EMAIL_PROVIDER=noop.
    with pytest.raises(RuntimeError, match="EMAIL_PROVIDER"):
        build_email_sender(
            make_settings(app_env="production", EMAIL_PROVIDER="noop", MFA_ENCRYPTION_KEY="01" * 32)
        )

    # Dev allows NoOpEmailSender.
    dev_sender = build_email_sender(make_settings(app_env="development", EMAIL_PROVIDER="noop"))
    assert isinstance(dev_sender, NoOpEmailSender)

    # SMTP sender configured from env sends both verification and password reset emails via smtplib.SMTP.
    smtp_sender = build_email_sender(
        make_settings(
            app_env="production",
            EMAIL_PROVIDER="smtp",
            SMTP_HOST="smtp.example.test",
            SMTP_PORT=587,
            SMTP_USER="mailer",
            SMTP_PASSWORD="smtp-password",
            SMTP_USE_TLS=True,
            SMTP_FROM_EMAIL="no-reply@afterhours.example",
            APP_BASE_URL="https://afterhours.example",
            MFA_ENCRYPTION_KEY="01" * 32,
        )
    )
    assert isinstance(smtp_sender, SmtpEmailSender)

    mock_smtp_instance = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance
    with patch("app.core.email.smtplib.SMTP", mock_smtp_cls):
        smtp_sender.send_verification_email("user@example.com", "verify-tok-123")
        smtp_sender.send_password_reset_email("user@example.com", "reset-tok-456")

    assert mock_smtp_instance.starttls.call_count == 2
    assert mock_smtp_instance.login.call_count == 2
    assert mock_smtp_instance.send_message.call_count == 2
    first_msg = mock_smtp_instance.send_message.call_args_list[0].args[0]
    second_msg = mock_smtp_instance.send_message.call_args_list[1].args[0]
    assert "verify-tok-123" in first_msg.get_content()
    assert "reset-tok-456" in second_msg.get_content()


def test_cleanup_expired_data_job_with_manual_clock_no_sleep(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    base_time = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    clock = ManualClock(base_time)
    app = create_app(
        make_settings(SAFETY_DEV_STUB=True, SAFETY_INLINE_WORKER=True),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    with TestClient(app) as tc:
        user, _ = register_user(tc, email_sender, email="clean@example.com", nickname="clean_u", verify=True)

        # Insert 1 expired & 1 fresh row in each target table.
        old_25h = base_time - timedelta(hours=25)
        fresh_1h = base_time - timedelta(hours=1)
        old_3d = base_time - timedelta(days=3)
        old_8d = base_time - timedelta(days=8)

        db_execute(
            test_db_url,
            """
            INSERT INTO idempotency_keys (user_id, endpoint, key, status_code, response_json, created_at)
            VALUES (%(u)s, 'POST /api/v1/posts', 'old-k', 201, '{}'::jsonb, %(old)s),
                   (%(u)s, 'POST /api/v1/posts', 'fresh-k', 201, '{}'::jsonb, %(fresh)s)
            """,
            {"u": user["id"], "old": old_25h, "fresh": fresh_1h},
        )
        db_execute(
            test_db_url,
            """
            INSERT INTO rate_limits (bucket, window_start, count)
            VALUES ('old-bucket', %(old)s, 5), ('fresh-bucket', %(fresh)s, 2)
            """,
            {"old": old_3d, "fresh": fresh_1h},
        )
        db_execute(
            test_db_url,
            """
            INSERT INTO sessions (user_id, token_hash, expires_at, revoked_at)
            VALUES (%(u)s, 'expired_hash', %(old)s, NULL),
                   (%(u)s, 'old_revoked_hash', %(future)s, %(old8)s)
            """,
            {"u": user["id"], "old": old_25h, "old8": old_8d, "future": base_time + timedelta(days=10)},
        )
        db_execute(
            test_db_url,
            """
            INSERT INTO jobs (type, payload, status, finished_at)
            VALUES ('embed_post', '{}'::jsonb, 'done', %(old8)s),
                   ('embed_post', '{}'::jsonb, 'done', %(fresh)s),
                   ('embed_post', '{}'::jsonb, 'queued', NULL)
            """,
            {"old8": old_8d, "fresh": fresh_1h},
        )

        # First cleanup pass removes ONLY expired entries.
        res1 = app.state.worker.run_cleanup_pass()
        assert res1 == {"idempotency_keys": 1, "rate_limits": 1, "sessions": 2, "done_jobs": 1}

        # Second pass at same clock time is idempotent (0 deleted).
        res2 = app.state.worker.run_cleanup_pass()
        assert res2 == {"idempotency_keys": 0, "rate_limits": 0, "sessions": 0, "done_jobs": 0}

        # Fresh rows remain intact.
        assert [r["key"] for r in db_execute(test_db_url, "SELECT key FROM idempotency_keys")] == ["fresh-k"]
        assert len(db_execute(test_db_url, "SELECT id FROM jobs")) == 2


def test_delete_me_immediate_cleanup_and_30d_purge_with_moderation_exception(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    base_time = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    clock = ManualClock(base_time)
    app = create_app(
        make_settings(SAFETY_DEV_STUB=True, SAFETY_INLINE_WORKER=True, RATE_LIMIT_ENABLED=False),
        email_sender=email_sender,
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    tc_u = TestClient(app)
    tc_u.__enter__()
    tc_other = TestClient(app)
    tc_other.__enter__()
    try:
        user, csrf = register_user(tc_u, email_sender, email="bye@example.com", nickname="bye_nick", verify=True)
        other, csrf_o = register_user(tc_other, email_sender, email="other_del@example.com", nickname="other_del", verify=True)

        # User creates 2 posts (one normal, one linked to an open moderation case) and embeds both.
        post_normal = tc_u.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Normal story to be purged after 30d", "is_anonymous": False},
            headers={"X-CSRF-Token": csrf},
        ).json()
        post_flagged = tc_u.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Flagged story held until 30d after resolve", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        ).json()
        assert app.state.worker.run_once(job_types=(JOB_EMBED_POST,)) is True
        assert app.state.worker.run_once(job_types=(JOB_EMBED_POST,)) is True
        assert len(db_execute(test_db_url, "SELECT post_id FROM post_embeddings")) == 2

        # Open moderation case on post_flagged + create a sanction to verify sanctions are preserved.
        case_id = db_execute(
            test_db_url,
            "INSERT INTO moderation_cases (source, target_post_id, priority) VALUES ('ai_flag', %(pid)s, 2) RETURNING id",
            {"pid": post_flagged["id"]},
        )[0]["id"]
        db_execute(
            test_db_url,
            "INSERT INTO user_sanctions (user_id, type, reason, created_by) VALUES (%(u)s, 'warning', 'keep record', %(by)s)",
            {"u": user["id"], "by": other["id"]},
        )

        # Open thread involving user with an in-flight scheduled letter.
        other_post = tc_other.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Other story", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_o},
        ).json()
        db_execute(
            test_db_url,
            """
            INSERT INTO similar_impressions (user_id, source_post_id, recommended_post_id, rank, score, model_name)
            VALUES (%(u)s, %(src)s, %(rec)s, 1, 0.9, 'hashing-1024')
            """,
            {"u": user["id"], "src": post_normal["id"], "rec": other_post["id"]},
        )
        r_th = tc_u.post(
            f"/api/v1/posts/{other_post['id']}/threads",
            json={"content": "Letter sent before account deletion"},
            headers={"X-CSRF-Token": csrf},
        ).json()
        tid = r_th["thread"]["id"]
        mid = r_th["message"]["id"]

        # DELETE /auth/me -> IMMEDIATELY removes posts, deletes embeddings, closes open thread, cancels scheduled letter, scrubs PII!
        r_del = tc_u.request(
            "DELETE",
            "/api/v1/auth/me",
            json={"password": "StrongPassword123!"},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_del.status_code == 202

        assert db_execute(test_db_url, "SELECT post_id FROM post_embeddings") == []
        p_statuses = {
            str(r["id"]): r["status"]
            for r in db_execute(test_db_url, "SELECT id, status::text AS status FROM posts WHERE user_id = %(u)s", {"u": user["id"]})
        }
        assert p_statuses[post_normal["id"]] == "removed"
        assert p_statuses[post_flagged["id"]] == "removed"
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(id)s", {"id": tid})[0]["status"] == "closed"
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_messages WHERE id = %(id)s", {"id": mid})[0]["status"] == "cancelled"

        # Worker anonymize_user completes and records audit log idempotently.
        assert app.state.worker.run_once(job_types=(JOB_ANONYMIZE_USER,)) is True
        u_row = db_execute(
            test_db_url,
            "SELECT email, password_hash, status::text AS status, mfa_enabled FROM users WHERE id = %(uid)s",
            {"uid": user["id"]},
        )[0]
        assert u_row["status"] == "deleted"
        assert u_row["email"].endswith("@anonymized.invalid")
        assert u_row["password_hash"] == "!ANONYMIZED"
        assert u_row["mfa_enabled"] is False
        pr_row = db_execute(test_db_url, "SELECT nickname, avatar_url, bio FROM profiles WHERE user_id = %(uid)s", {"uid": user["id"]})[0]
        assert pr_row["nickname"].startswith("deleted_")
        assert pr_row["avatar_url"] is None and pr_row["bio"] is None

        # Set deleted_at to ManualClock base_time so we test exact 30-day purge without sleep.
        db_execute(test_db_url, "UPDATE users SET deleted_at = %(ts)s WHERE id = %(uid)s", {"ts": base_time, "uid": user["id"]})

        # Day 29: nothing purged yet.
        clock.advance(timedelta(days=29))
        assert app.state.worker.run_purge_pass() == {"posts_purged": 0, "messages_purged": 0}

        # Day 31: normal post & letter purged to '[đã xóa]'; flagged post with OPEN case is PRESERVED!
        clock.advance(timedelta(days=2))
        assert app.state.worker.run_purge_pass() == {"posts_purged": 1, "messages_purged": 1}
        contents = {
            str(r["id"]): r["content"]
            for r in db_execute(test_db_url, "SELECT id, content FROM posts WHERE user_id = %(u)s", {"u": user["id"]})
        }
        assert contents[post_normal["id"]] == "[đã xóa]"
        assert contents[post_flagged["id"]] == "Flagged story held until 30d after resolve"
        assert db_execute(test_db_url, "SELECT content FROM letter_messages WHERE id = %(id)s", {"id": mid})[0]["content"] == "[đã xóa]"

        # Resolve the case at day 31 -> at day 50 (19d post-resolve) STILL preserved!
        resolved_ts = clock.now()
        db_execute(
            test_db_url,
            "UPDATE moderation_cases SET status = 'resolved', resolution = 'removed', resolved_at = %(ts)s WHERE id = %(cid)s",
            {"ts": resolved_ts, "cid": case_id},
        )
        clock.advance(timedelta(days=19))
        assert app.state.worker.run_purge_pass() == {"posts_purged": 0, "messages_purged": 0}

        # At day 62 (31d post-resolve): flagged post is NOW purged to '[đã xóa]'; re-run is idempotent!
        clock.advance(timedelta(days=12))
        assert app.state.worker.run_purge_pass() == {"posts_purged": 1, "messages_purged": 0}
        assert app.state.worker.run_purge_pass() == {"posts_purged": 0, "messages_purged": 0}
        assert db_execute(test_db_url, "SELECT content FROM posts WHERE id = %(id)s", {"id": post_flagged["id"]})[0]["content"] == "[đã xóa]"

        # Preserved records: users.id, status, user_sanctions, audit_logs.
        assert len(db_execute(test_db_url, "SELECT id FROM user_sanctions WHERE user_id = %(u)s", {"u": user["id"]})) == 1
        assert len(db_execute(test_db_url, "SELECT id FROM audit_logs WHERE action = 'system.purge_deleted_content'")) == 2
    finally:
        tc_other.__exit__(None, None, None)
        tc_u.__exit__(None, None, None)


def test_security_headers_body_size_limit_and_production_guards(make_settings, email_sender: CaptureEmailSender):
    # COOKIE_SECURE=False rejected in production!
    with pytest.raises(RuntimeError, match="COOKIE_SECURE"):
        create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="auto",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=False,
                MFA_ENCRYPTION_KEY="01" * 32,
            ),
            email_sender=email_sender,
        )

    # Wildcard CORS rejected in production.
    with pytest.raises(RuntimeError, match="CORS_ALLOWED_ORIGINS"):
        create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="auto",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                CORS_ALLOWED_ORIGINS="*",
                MFA_ENCRYPTION_KEY="01" * 32,
            ),
            email_sender=email_sender,
        )

    # Dev default secret_key rejected in production.
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="auto",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                SECRET_KEY="dev-only-change-me-in-production-32bytes-min",
                MFA_ENCRYPTION_KEY="01" * 32,
            ),
            email_sender=email_sender,
        )

    # Security headers & 413 body size limit.
    app = create_app(
        make_settings(MAX_REQUEST_BODY_BYTES=256, COOKIE_SECURE=True),
        email_sender=email_sender,
    )
    with TestClient(app) as tc:
        r_ok = tc.get("/health")
        assert r_ok.status_code == 200
        assert r_ok.headers["x-content-type-options"] == "nosniff"
        assert r_ok.headers["x-frame-options"] == "DENY"
        assert r_ok.headers["referrer-policy"] == "no-referrer"
        assert "strict-transport-security" in r_ok.headers

        r_big = tc.post("/api/v1/auth/forgot-password", json={"email": "a" * 400 + "@example.com"})
        assert r_big.status_code == 413
        assert r_big.json()["error"]["code"] == "VALIDATION_ERROR"
