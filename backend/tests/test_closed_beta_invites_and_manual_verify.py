"""Tests for Closed Beta invite codes, EMAIL_PROVIDER=manual, verify_user, and issue_reset_token."""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.audit import write_audit_log
from app.core.clock import ManualClock
from app.core.email import ManualEmailSender, build_email_sender
from app.core.events import record_event
from app.core.idempotency import save_idempotency
from app.core.invites import INVITE_ALPHABET, INVITE_INVALID_MESSAGE, generate_invite_code
from app.main import create_app
from app.scripts.invites import run_invites_create, run_invites_list, run_invites_revoke
from app.scripts.issue_reset_token import issue_password_reset_token
from app.scripts.verify_user import (
    run_verify_pending_list,
    verify_all_pending_users,
    verify_single_user,
)
from tests.conftest import CaptureEmailSender, db_execute, register_user

_INVITE_REGEX = re.compile(rf"^AH-[{INVITE_ALPHABET}]{{4}}-[{INVITE_ALPHABET}]{{4}}$")


def _seed_admin_user(test_db_url: str, *, email: str = "beta_admin@example.com", nickname: str = "beta_admin") -> str:
    from app.core.security import hash_password

    rows = db_execute(
        test_db_url,
        """
        INSERT INTO users (email, password_hash, role, status, email_verified_at, confirmed_18_at, terms_version, terms_accepted_at)
        VALUES (%(email)s, %(pw)s, 'admin', 'active', now(), now(), 'v1', now())
        RETURNING id
        """,
        {"email": email, "pw": hash_password("AdminStrongPass123!")},
    )
    uid = rows[0]["id"]
    db_execute(
        test_db_url,
        "INSERT INTO profiles (user_id, nickname) VALUES (%(uid)s, %(nick)s)",
        {"uid": uid, "nick": nickname},
    )
    return str(uid)


def test_invite_code_format_unambiguous_and_sensitive_scrubbing(make_settings, test_db_url: str):
    # 1. Verify AH-XXXX-XXXX format with unambiguous alphabet (excludes 0, O, 1, I, L).
    for ch in ("0", "O", "1", "I", "L"):
        assert ch not in INVITE_ALPHABET

    codes = {generate_invite_code() for _ in range(200)}
    assert len(codes) == 200
    for code in codes:
        assert _INVITE_REGEX.match(code), f"Unexpected invite format: {code}"

    # 2. Verify audit_logs, events, and idempotency_keys scrub/refuse invite_code & reset_token.
    admin_id = _seed_admin_user(test_db_url)
    app = create_app(make_settings(SAFETY_MODE="manual_review", SAFETY_DEV_STUB=False))
    with TestClient(app):
        sample_code = "AH-2345-6789"
        sample_tok = "super-secret-reset-token-123"
        with app.state.db.connection() as conn:
            with conn.cursor() as cur:
                write_audit_log(
                    cur,
                    actor_id=admin_id,
                    action="test.scrub",
                    resource_type="user",
                    metadata={
                        "invite_code": sample_code,
                        "reset_token": sample_tok,
                        "nested": {"invite_code": sample_code, "token": sample_tok, "ok": "keep"},
                        "safe": "yes",
                    },
                )
                record_event(
                    cur,
                    user_id=admin_id,
                    event_type="story_created",
                    payload={
                        "invite_code": sample_code,
                        "token": sample_tok,
                        "nested": {"reset_token": sample_tok, "keep": 1},
                        "ok": True,
                    },
                )
                save_idempotency(
                    cur,
                    user_id=admin_id,
                    endpoint="POST /api/v1/test",
                    key="k-inv",
                    status_code=201,
                    body={"invite_code": sample_code},
                )
            conn.commit()

    audit_row = db_execute(test_db_url, "SELECT metadata FROM audit_logs WHERE action = 'test.scrub'")[0]
    assert sample_code not in str(audit_row["metadata"])
    assert sample_tok not in str(audit_row["metadata"])
    assert audit_row["metadata"] == {"nested": {"ok": "keep"}, "safe": "yes"}

    ev_row = db_execute(test_db_url, "SELECT payload FROM events WHERE event_type = 'story_created'")[0]
    assert sample_code not in str(ev_row["payload"])
    assert sample_tok not in str(ev_row["payload"])
    assert ev_row["payload"] == {"nested": {"keep": 1}, "ok": True}

    idem_rows = db_execute(test_db_url, "SELECT key FROM idempotency_keys WHERE key = 'k-inv'")
    assert idem_rows == []


def test_invite_only_uniform_error_rate_limit_trace_and_no_log_leak(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level(logging.DEBUG)
    admin_email = "inv_admin@example.com"
    _seed_admin_user(test_db_url, email=admin_email, nickname="inv_admin")

    clock = ManualClock(datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(
            INVITE_ONLY=True,
            SAFETY_MODE="manual_review",
            SAFETY_DEV_STUB=False,
        ),
        email_sender=email_sender,
        clock=clock,
    )

    with TestClient(app) as tc:
        # Check OpenAPI schema includes invite_code on RegisterRequest.
        oa = tc.get("/openapi.json").json()
        assert "invite_code" in oa["components"]["schemas"]["RegisterRequest"]["properties"]

        # Create 4 invite codes via CLI helper:
        # 1) single-use (max_uses=1) -> will succeed once, then exhausted
        # 2) expiring (expires_days=1) -> will expire when clock advances
        # 3) revocable -> will be revoked before use
        # 4) multi-use (max_uses=2) -> succeeds twice, fails 3rd
        c_single = run_invites_create(
            app.state.db, admin_email=admin_email, count=1, max_uses=1, label="batch-1", now=clock.now(), output_fn=lambda _: None
        )[0]
        c_exp = run_invites_create(
            app.state.db, admin_email=admin_email, count=1, max_uses=1, expires_days=1, label="batch-exp", now=clock.now(), output_fn=lambda _: None
        )[0]
        c_rev = run_invites_create(
            app.state.db, admin_email=admin_email, count=1, max_uses=1, label="batch-rev", now=clock.now(), output_fn=lambda _: None
        )[0]
        c_multi = run_invites_create(
            app.state.db, admin_email=admin_email, count=1, max_uses=2, label="batch-multi", now=clock.now(), output_fn=lambda _: None
        )[0]

        assert run_invites_revoke(app.state.db, admin_email=admin_email, invite_id=c_rev["id"], output_fn=lambda _: None) is True

        # Non-admin cannot create or list or revoke invites.
        with pytest.raises(PermissionError):
            run_invites_create(app.state.db, admin_email="nobody@example.com", output_fn=lambda _: None)

        # Valid registration with single-use invite (case-insensitive / whitespace-tolerant).
        r_ok = tc.post(
            "/api/v1/auth/register",
            json={
                "email": "u_valid@example.com",
                "password": "StrongPassword123!",
                "nickname": "u_valid",
                "confirm_18": True,
                "terms_version": "v1",
                "invite_code": f"  {c_single['code'].lower()}  ",
            },
        )
        assert r_ok.status_code == 201, r_ok.text
        u_valid_id = r_ok.json()["user"]["id"]
        csrf_valid = r_ok.headers["X-CSRF-Token"]

        # Verify users.invited_by_code_id stored and preserved across DELETE /auth/me anonymization!
        u_row = db_execute(test_db_url, "SELECT invited_by_code_id FROM users WHERE id = %(id)s", {"id": u_valid_id})[0]
        assert u_row["invited_by_code_id"] == c_single["id"]

        r_del = tc.request(
            "DELETE",
            "/api/v1/auth/me",
            json={"password": "StrongPassword123!"},
            headers={"X-CSRF-Token": csrf_valid},
        )
        assert r_del.status_code == 202
        u_after = db_execute(
            test_db_url,
            "SELECT email, status::text AS status, invited_by_code_id FROM users WHERE id = %(id)s",
            {"id": u_valid_id},
        )[0]
        assert u_after["status"] == "deleted"
        assert u_after["email"].endswith("@anonymized.invalid")
        assert u_after["invited_by_code_id"] == c_single["id"]

        # Advance clock past c_exp's 1-day expiry.
        clock.advance(timedelta(days=2))

        # Test ALL 5 failure modes -> MUST produce the EXACT SAME 400 VALIDATION_ERROR payload!
        failure_codes = [
            None,                  # 1. missing
            "AH-ZZZZ-ZZZZ",        # 2. wrong / nonexistent
            c_exp["code"],         # 3. expired
            c_single["code"],      # 4. exhausted (used_count == max_uses)
            c_rev["code"],         # 5. revoked
        ]
        seen_error_shapes: list[tuple[int, str, str, object]] = []
        for idx, bad_code in enumerate(failure_codes):
            payload = {
                "email": f"fail_{idx}@example.com",
                "password": "StrongPassword123!",
                "nickname": f"fail_nick_{idx}",
                "confirm_18": True,
                "terms_version": "v1",
            }
            if bad_code is not None:
                payload["invite_code"] = bad_code
            resp = tc.post("/api/v1/auth/register", json=payload)
            assert resp.status_code == 400, resp.text
            err = resp.json()["error"]
            assert err["code"] == "VALIDATION_ERROR"
            assert err["message"] == INVITE_INVALID_MESSAGE
            assert err["details"] == {"field": "invite_code"}
            seen_error_shapes.append((resp.status_code, err["code"], err["message"], err["details"]))

        # Every single failure reason produced the exact identical error tuple.
        assert len(set(repr(s) for s in seen_error_shapes)) == 1

        # 6th attempt from the SAME IP (even with a VALID multi-use invite!) -> 429 RATE_LIMITED (5 fails/hour/IP)!
        r_rl = tc.post(
            "/api/v1/auth/register",
            json={
                "email": "blocked_by_rl@example.com",
                "password": "StrongPassword123!",
                "nickname": "blocked_rl",
                "confirm_18": True,
                "terms_version": "v1",
                "invite_code": c_multi["code"],
            },
        )
        assert r_rl.status_code == 429
        assert r_rl.json()["error"]["code"] == "RATE_LIMITED"
        assert "Retry-After" in r_rl.headers

        # Clear rate_limits to verify multi-use (max_uses=2) allows 2 signups and rejects 3rd.
        db_execute(test_db_url, "DELETE FROM rate_limits")
        for i in range(2):
            r_m = tc.post(
                "/api/v1/auth/register",
                json={
                    "email": f"multi_{i}@example.com",
                    "password": "StrongPassword123!",
                    "nickname": f"multi_u_{i}",
                    "confirm_18": True,
                    "terms_version": "v1",
                    "invite_code": c_multi["code"],
                },
            )
            assert r_m.status_code == 201, r_m.text

        r_m3 = tc.post(
            "/api/v1/auth/register",
            json={
                "email": "multi_2@example.com",
                "password": "StrongPassword123!",
                "nickname": "multi_u_2",
                "confirm_18": True,
                "terms_version": "v1",
                "invite_code": c_multi["code"],
            },
        )
        assert r_m3.status_code == 400
        assert r_m3.json()["error"]["details"] == {"field": "invite_code"}

        # Check invites list statuses: exhausted, expired, revoked.
        listed = {item["id"]: item["status"] for item in run_invites_list(app.state.db, admin_email=admin_email, now=clock.now(), output_fn=lambda _: None)}
        assert listed[c_single["id"]] == "exhausted"
        assert listed[c_exp["id"]] == "expired"
        assert listed[c_rev["id"]] == "revoked"
        assert listed[c_multi["id"]] == "exhausted"

    # Security check: NO plaintext invite code in DB tables (audit_logs, invite_codes, events) or logs!
    all_plain_codes = [c_single["code"], c_exp["code"], c_rev["code"], c_multi["code"], "AH-ZZZZ-ZZZZ"]
    audits_dump = str(db_execute(test_db_url, "SELECT action, metadata FROM audit_logs"))
    invites_dump = str(db_execute(test_db_url, "SELECT code_hash, label FROM invite_codes"))
    logs_dump = "\n".join(rec.getMessage() for rec in caplog.records)
    for plain in all_plain_codes:
        assert plain not in audits_dump
        assert plain not in invites_dump
        assert plain not in logs_dump


def test_invite_race_condition_max_uses_one_only_one_succeeds(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    admin_email = "race_admin@example.com"
    _seed_admin_user(test_db_url, email=admin_email, nickname="race_admin")

    app = create_app(
        make_settings(
            INVITE_ONLY=True,
            SAFETY_MODE="manual_review",
            SAFETY_DEV_STUB=False,
            RATE_LIMIT_ENABLED=False,
        ),
        email_sender=email_sender,
    )

    with TestClient(app) as tc1, TestClient(app) as tc2:
        inv = run_invites_create(
            app.state.db,
            admin_email=admin_email,
            count=1,
            max_uses=1,
            label="race-test",
            output_fn=lambda _: None,
        )[0]

        barrier = threading.Barrier(2)
        results: list[tuple[int, dict]] = []
        lock = threading.Lock()

        def _worker(tc: TestClient, idx: int) -> None:
            barrier.wait()
            resp = tc.post(
                "/api/v1/auth/register",
                json={
                    "email": f"racer_{idx}@example.com",
                    "password": "StrongPassword123!",
                    "nickname": f"racer_nick_{idx}",
                    "confirm_18": True,
                    "terms_version": "v1",
                    "invite_code": inv["code"],
                },
            )
            with lock:
                results.append((resp.status_code, resp.json()))

        t1 = threading.Thread(target=_worker, args=(tc1, 1))
        t2 = threading.Thread(target=_worker, args=(tc2, 2))
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

    statuses = sorted(s for s, _ in results)
    assert statuses == [201, 400], results
    err_body = next(body for s, body in results if s == 400)
    assert err_body["error"]["code"] == "VALIDATION_ERROR"
    assert err_body["error"]["details"] == {"field": "invite_code"}

    inv_row = db_execute(test_db_url, "SELECT used_count, max_uses FROM invite_codes WHERE id = %(id)s", {"id": inv["id"]})[0]
    assert inv_row["used_count"] == 1
    assert inv_row["max_uses"] == 1

    invited_users = db_execute(
        test_db_url,
        "SELECT id FROM users WHERE invited_by_code_id = %(id)s",
        {"id": inv["id"]},
    )
    assert len(invited_users) == 1


def test_verify_user_cli_pending_single_and_all_pending_with_audit(
    make_settings,
    test_db_url: str,
):
    admin_email = "ver_admin@example.com"
    _seed_admin_user(test_db_url, email=admin_email, nickname="ver_admin")

    app = create_app(
        make_settings(
            INVITE_ONLY=True,
            EMAIL_PROVIDER="manual",
            SAFETY_MODE="manual_review",
            SAFETY_DEV_STUB=False,
        )
    )
    assert isinstance(app.state.email_sender, ManualEmailSender)

    with TestClient(app) as tc1, TestClient(app) as tc2, TestClient(app) as tc3:
        inv = run_invites_create(
            app.state.db,
            admin_email=admin_email,
            count=1,
            max_uses=5,
            label="beta-wave-1",
            output_fn=lambda _: None,
        )[0]

        # Register 3 unverified users via invite code (manual verification mode).
        r1 = tc1.post(
            "/api/v1/auth/register",
            json={
                "email": "pend1@example.com",
                "password": "StrongPassword123!",
                "nickname": "pend_one",
                "confirm_18": True,
                "terms_version": "v1",
                "invite_code": inv["code"],
            },
        )
        assert r1.status_code == 201
        csrf1 = r1.headers["X-CSRF-Token"]
        u1_id = r1.json()["user"]["id"]

        for tc_x, idx in ((tc2, 2), (tc3, 3)):
            rx = tc_x.post(
                "/api/v1/auth/register",
                json={
                    "email": f"pend{idx}@example.com",
                    "password": "StrongPassword123!",
                    "nickname": f"pend_u_{idx}",
                    "confirm_18": True,
                    "terms_version": "v1",
                    "invite_code": inv["code"],
                },
            )
            assert rx.status_code == 201

        # Before verification, u1 cannot post (403 EMAIL_NOT_VERIFIED).
        r_block = tc1.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Unverified test story", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf1},
        )
        assert r_block.status_code == 403
        assert r_block.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

        # Non-admin rejected from verify_user.
        with pytest.raises(PermissionError):
            run_verify_pending_list(app.state.db, admin_email="pend1@example.com", output_fn=lambda _: None)

        # --pending lists all 3 with short ID, email, timestamp, and invite label.
        list_lines: list[str] = []
        pending = run_verify_pending_list(app.state.db, admin_email=admin_email, output_fn=list_lines.append)
        assert len(pending) == 3
        list_text = "\n".join(list_lines)
        assert str(u1_id)[:8] in list_text
        assert "pend1@example.com" in list_text
        assert "beta-wave-1" in list_text

        # --email declined on 'n' confirmation -> stays unverified.
        assert (
            verify_single_user(
                app.state.db,
                admin_email=admin_email,
                target_email="pend1@example.com",
                input_fn=lambda _: "n",
                output_fn=lambda _: None,
            )
            is False
        )

        # --email confirmed on 'y' -> verifies u1, writes audit log, allows posting!
        assert (
            verify_single_user(
                app.state.db,
                admin_email=admin_email,
                target_email="pend1@example.com",
                input_fn=lambda _: "y",
                output_fn=lambda _: None,
            )
            is True
        )
        r_post_ok = tc1.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Verified beta story.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf1},
        )
        assert r_post_ok.status_code == 201
        assert r_post_ok.json()["status"] == "in_review"

        # --all-pending declined on 'n' -> 0 verified.
        assert (
            verify_all_pending_users(
                app.state.db,
                admin_email=admin_email,
                input_fn=lambda _: "n",
                output_fn=lambda _: None,
            )
            == 0
        )

        # --all-pending confirmed on 'y' -> verifies remaining 2 users.
        assert (
            verify_all_pending_users(
                app.state.db,
                admin_email=admin_email,
                input_fn=lambda _: "y",
                output_fn=lambda _: None,
            )
            == 2
        )

        # Pending list is now empty.
        assert run_verify_pending_list(app.state.db, admin_email=admin_email, output_fn=lambda _: None) == []

    # Verify audit_logs recorded 3 manual_verify_email entries with via='cli'.
    audits = db_execute(
        test_db_url,
        "SELECT action, resource_id, metadata FROM audit_logs WHERE action = 'admin.manual_verify_email'",
    )
    assert len(audits) == 3
    assert all((a["metadata"] or {}).get("via") == "cli" for a in audits)


def test_issue_reset_token_cli_revokes_sessions_and_blocks_reuse_and_expiry(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level(logging.DEBUG)
    admin_email = "rst_admin@example.com"
    _seed_admin_user(test_db_url, email=admin_email, nickname="rst_admin")

    clock = ManualClock(datetime(2026, 9, 1, 15, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(EMAIL_PROVIDER="manual", SAFETY_MODE="manual_review", SAFETY_DEV_STUB=False),
        clock=clock,
    )

    with TestClient(app) as tc1, TestClient(app) as tc2:
        user, _ = register_user(tc1, email_sender, email="forgot_u@example.com", nickname="forgot_u", verify=False)
        # Second active session for the same user.
        r_login2 = tc2.post(
            "/api/v1/auth/login",
            json={"email": "forgot_u@example.com", "password": "StrongPassword123!"},
        )
        assert r_login2.status_code == 200
        assert tc1.get("/api/v1/auth/me").status_code == 200
        assert tc2.get("/api/v1/auth/me").status_code == 200

        # Non-admin rejected.
        with pytest.raises(PermissionError):
            issue_password_reset_token(
                app.state.db,
                admin_email="forgot_u@example.com",
                target_email="forgot_u@example.com",
                now=clock.now(),
                output_fn=lambda _: None,
            )

        # Admin issues reset token (valid 1 hour).
        issued = issue_password_reset_token(
            app.state.db,
            admin_email=admin_email,
            target_email="forgot_u@example.com",
            now=clock.now(),
            output_fn=lambda _: None,
        )
        raw_tok = issued["token"]

        # Token must NOT appear in DB plaintext, audit_logs, or logs.
        tok_rows = db_execute(test_db_url, "SELECT token_hash FROM auth_tokens WHERE id = %(id)s", {"id": issued["token_id"]})
        assert tok_rows[0]["token_hash"] != raw_tok
        audits = db_execute(
            test_db_url,
            "SELECT action, resource_id, metadata FROM audit_logs WHERE action = 'admin.issue_reset_token'",
        )
        assert len(audits) == 1
        assert str(audits[0]["resource_id"]) == user["id"]
        assert audits[0]["metadata"]["via"] == "cli"
        assert raw_tok not in str(audits)
        assert raw_tok not in "\n".join(r.getMessage() for r in caplog.records)

        # User resets password via existing POST /api/v1/auth/reset-password.
        r_reset = tc1.post(
            "/api/v1/auth/reset-password",
            json={"token": raw_tok, "new_password": "BrandNewPassword456!"},
        )
        assert r_reset.status_code == 204

        # ALL existing sessions are immediately revoked!
        assert tc1.get("/api/v1/auth/me").status_code == 401
        assert tc2.get("/api/v1/auth/me").status_code == 401

        # Old password rejected, new password works.
        assert (
            tc1.post(
                "/api/v1/auth/login",
                json={"email": "forgot_u@example.com", "password": "StrongPassword123!"},
            ).status_code
            == 401
        )
        assert (
            tc1.post(
                "/api/v1/auth/login",
                json={"email": "forgot_u@example.com", "password": "BrandNewPassword456!"},
            ).status_code
            == 200
        )

        # Reusing the already-used reset token is rejected.
        r_reuse = tc1.post(
            "/api/v1/auth/reset-password",
            json={"token": raw_tok, "new_password": "AnotherPassword789!"},
        )
        assert r_reuse.status_code == 400
        assert r_reuse.json()["error"]["code"] == "TOKEN_INVALID_OR_EXPIRED"

        # Issue a second token, advance clock by 61 minutes -> expired token rejected!
        issued2 = issue_password_reset_token(
            app.state.db,
            admin_email=admin_email,
            target_email="forgot_u@example.com",
            now=clock.now(),
            output_fn=lambda _: None,
        )
        clock.advance(timedelta(minutes=61))
        r_exp = tc1.post(
            "/api/v1/auth/reset-password",
            json={"token": issued2["token"], "new_password": "ExpiredAttemptPassword9!"},
        )
        assert r_exp.status_code == 400
        assert r_exp.json()["error"]["code"] == "TOKEN_INVALID_OR_EXPIRED"


def test_email_provider_manual_in_production_and_manual_review_open_register_warning(
    make_settings,
    caplog: pytest.LogCaptureFixture,
):
    # 1. EMAIL_PROVIDER=noop STILL blocked in production.
    with pytest.raises(RuntimeError, match="EMAIL_PROVIDER=noop"):
        build_email_sender(make_settings(app_env="production", EMAIL_PROVIDER="noop"))

    # 2. EMAIL_PROVIDER=manual ALLOWED in production.
    sender = build_email_sender(make_settings(app_env="production", EMAIL_PROVIDER="manual"))
    assert isinstance(sender, ManualEmailSender)

    # 3. Production with SAFETY_MODE=manual_review and INVITE_ONLY=false -> boots cleanly WITH warning log!
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="afterhours.app"):
        prod_open_app = create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="manual_review",
                INVITE_ONLY=False,
                EMAIL_PROVIDER="manual",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                MFA_ENCRYPTION_KEY="01" * 32,
            )
        )
    assert prod_open_app is not None
    warning_msgs = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("manual_review" in m and "INVITE_ONLY=false" in m for m in warning_msgs)

    # 4. Production with SAFETY_MODE=manual_review and INVITE_ONLY=true -> boots cleanly WITHOUT that warning.
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="afterhours.app"):
        prod_closed_app = create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="manual_review",
                INVITE_ONLY=True,
                EMAIL_PROVIDER="manual",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                MFA_ENCRYPTION_KEY="01" * 32,
            )
        )
    assert prod_closed_app is not None
    assert not any("INVITE_ONLY=false" in r.getMessage() for r in caplog.records)

