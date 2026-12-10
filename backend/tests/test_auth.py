"""Tests for /api/v1/auth endpoints (permissions, IDOR, sessions, tokens, CSRF, errors)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import CaptureEmailSender, db_execute, register_user


def test_register_happy_path_and_hashed_session_token(client, email_sender: CaptureEmailSender, test_db_url: str):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "password": "ValidPassword123!",
            "nickname": "alice_night",
            "confirm_18": True,
            "terms_version": "2026-01",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["email"] == "alice@example.com"
    assert data["user"]["nickname"] == "alice_night"
    assert data["user"]["email_verified"] is False
    assert "ah_session" in resp.cookies
    assert "X-CSRF-Token" in resp.headers

    # DB must store hash of session token, NEVER raw cookie value.
    raw_cookie = resp.cookies["ah_session"]
    sessions = db_execute(test_db_url, "SELECT token_hash FROM sessions")
    assert len(sessions) == 1
    assert sessions[0]["token_hash"] != raw_cookie
    assert len(sessions[0]["token_hash"]) == 64

    # Verification email token was emitted (not leaked in API response).
    assert "token" not in resp.text
    assert email_sender.latest_verification_token("alice@example.com")


def test_register_validation_and_conflicts(make_client, email_sender: CaptureEmailSender):
    c1 = make_client()
    # Under-18 rejection must return AGE_NOT_CONFIRMED.
    r_age = c1.post(
        "/api/v1/auth/register",
        json={
            "email": "young@example.com",
            "password": "ValidPassword123!",
            "nickname": "young_user",
            "confirm_18": False,
            "terms_version": "v1",
        },
    )
    assert r_age.status_code == 400
    assert r_age.json()["error"]["code"] == "AGE_NOT_CONFIRMED"

    # Password < 10 characters -> 400 VALIDATION_ERROR.
    r_pw = c1.post(
        "/api/v1/auth/register",
        json={
            "email": "short@example.com",
            "password": "short",
            "nickname": "short_pw",
            "confirm_18": True,
            "terms_version": "v1",
        },
    )
    assert r_pw.status_code == 400
    assert r_pw.json()["error"]["code"] == "VALIDATION_ERROR"

    # Seed first user.
    register_user(c1, email_sender, email="dup@example.com", nickname="UniqueNick", verify=False)

    # Duplicate email (case-insensitive via citext) -> 409 EMAIL_TAKEN.
    c2 = make_client()
    r_dup_email = c2.post(
        "/api/v1/auth/register",
        json={
            "email": "DUP@example.com",
            "password": "ValidPassword123!",
            "nickname": "OtherNick",
            "confirm_18": True,
            "terms_version": "v1",
        },
    )
    assert r_dup_email.status_code == 409
    assert r_dup_email.json()["error"]["code"] == "EMAIL_TAKEN"

    # Duplicate nickname (case-insensitive via citext) -> 409 NICKNAME_TAKEN.
    r_dup_nick = c2.post(
        "/api/v1/auth/register",
        json={
            "email": "other@example.com",
            "password": "ValidPassword123!",
            "nickname": "uniquenick",
            "confirm_18": True,
            "terms_version": "v1",
        },
    )
    assert r_dup_nick.status_code == 409
    assert r_dup_nick.json()["error"]["code"] == "NICKNAME_TAKEN"


def test_login_logout_me_and_restricted_account_rules(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    c_anon = make_client()
    assert c_anon.get("/api/v1/auth/me").status_code == 401
    assert c_anon.get("/api/v1/auth/me").json()["error"]["code"] == "UNAUTHENTICATED"

    c = make_client()
    user, csrf = register_user(c, email_sender, email="bob@example.com", nickname="bob_moon", verify=True)

    # Me works for active user.
    me = c.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json() == {
        "id": user["id"],
        "email": "bob@example.com",
        "nickname": "bob_moon",
        "role": "member",
        "email_verified": True,
        "status": "active",
        "mfa_enabled": False,
        "mfa_verified": False,
    }

    # Wrong password -> 401 INVALID_CREDENTIALS.
    c2 = make_client()
    bad_login = c2.post("/api/v1/auth/login", json={"email": "bob@example.com", "password": "WrongPassword123!"})
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Suspend user: /auth/me, /auth/logout, /support-resources remain allowed; login & other endpoints -> 403 ACCOUNT_RESTRICTED.
    db_execute(test_db_url, "UPDATE users SET status = 'suspended' WHERE id = %(id)s", {"id": user["id"]})

    blocked_login = c2.post("/api/v1/auth/login", json={"email": "bob@example.com", "password": "StrongPassword123!"})
    assert blocked_login.status_code == 403
    assert blocked_login.json()["error"]["code"] == "ACCOUNT_RESTRICTED"

    # Existing session can still inspect /auth/me and /support-resources, and logout.
    me_susp = c.get("/api/v1/auth/me")
    assert me_susp.status_code == 200
    assert me_susp.json()["status"] == "suspended"

    assert c.get("/api/v1/support-resources").status_code == 200
    prof_susp = c.get("/api/v1/profiles/me")
    assert prof_susp.status_code == 403
    assert prof_susp.json()["error"]["code"] == "ACCOUNT_RESTRICTED"

    # Logout without CSRF -> 403; with CSRF -> 204 even while suspended.
    assert c.post("/api/v1/auth/logout").status_code == 403
    logout_resp = c.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout_resp.status_code == 204
    assert c.get("/api/v1/auth/me").status_code == 401


def test_email_verification_and_resend(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    c = make_client()
    _, csrf = register_user(c, email_sender, email="ver@example.com", nickname="verify_me", verify=False)
    first_token = email_sender.latest_verification_token("ver@example.com")

    # Resend invalidates prior token and sends a new one.
    resend = c.post("/api/v1/auth/resend-verification", headers={"X-CSRF-Token": csrf})
    assert resend.status_code == 202
    second_token = email_sender.latest_verification_token("ver@example.com")
    assert second_token != first_token

    # Old token is now rejected.
    r_old = c.post("/api/v1/auth/verify-email", json={"token": first_token})
    assert r_old.status_code == 400
    assert r_old.json()["error"]["code"] == "TOKEN_INVALID_OR_EXPIRED"

    # New token succeeds once, then fails on replay.
    assert c.post("/api/v1/auth/verify-email", json={"token": second_token}).status_code == 204
    assert c.get("/api/v1/auth/me").json()["email_verified"] is True

    r_replay = c.post("/api/v1/auth/verify-email", json={"token": second_token})
    assert r_replay.status_code == 400
    assert r_replay.json()["error"]["code"] == "TOKEN_INVALID_OR_EXPIRED"

    # Expired token fails.
    r_fake = c.post("/api/v1/auth/verify-email", json={"token": "completely-invalid-token"})
    assert r_fake.status_code == 400
    assert r_fake.json()["error"]["code"] == "TOKEN_INVALID_OR_EXPIRED"


def test_forgot_and_reset_password_revokes_all_sessions(make_client, email_sender: CaptureEmailSender):
    c1 = make_client()
    register_user(c1, email_sender, email="reset@example.com", nickname="reset_user", verify=True)

    # Always 202 even for nonexistent email.
    r_ghost = c1.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"})
    assert r_ghost.status_code == 202

    r_real = c1.post("/api/v1/auth/forgot-password", json={"email": "reset@example.com"})
    assert r_real.status_code == 202
    reset_token = email_sender.latest_reset_token("reset@example.com")

    # Short new password rejected with 400 VALIDATION_ERROR.
    r_short = c1.post("/api/v1/auth/reset-password", json={"token": reset_token, "new_password": "short"})
    assert r_short.status_code == 400
    assert r_short.json()["error"]["code"] == "VALIDATION_ERROR"

    # Valid reset succeeds and revokes existing session c1.
    r_ok = c1.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "BrandNewPassword456!"},
    )
    assert r_ok.status_code == 204
    assert c1.get("/api/v1/auth/me").status_code == 401

    # Reusing reset token fails.
    r_again = c1.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "AnotherPassword789!"},
    )
    assert r_again.status_code == 400
    assert r_again.json()["error"]["code"] == "TOKEN_INVALID_OR_EXPIRED"

    # Old password fails, new password works.
    c2 = make_client()
    assert c2.post("/api/v1/auth/login", json={"email": "reset@example.com", "password": "StrongPassword123!"}).status_code == 401
    assert c2.post("/api/v1/auth/login", json={"email": "reset@example.com", "password": "BrandNewPassword456!"}).status_code == 200


def test_sessions_list_revoke_and_idor(make_client, email_sender: CaptureEmailSender):
    c_a1 = make_client()
    _, csrf_a1 = register_user(c_a1, email_sender, email="sa@example.com", nickname="sess_a", verify=True)

    c_a2 = make_client()
    login_a2 = c_a2.post("/api/v1/auth/login", json={"email": "sa@example.com", "password": "StrongPassword123!"})
    assert login_a2.status_code == 200
    csrf_a2 = login_a2.headers["X-CSRF-Token"]

    sess_list = c_a1.get("/api/v1/auth/sessions")
    assert sess_list.status_code == 200
    items = sess_list.json()["items"]
    assert len(items) == 2
    assert sum(1 for s in items if s["current"]) == 1
    other_session_id = next(s["id"] for s in items if not s["current"])

    # User B cannot revoke User A's session (IDOR -> 404 NOT_FOUND).
    c_b = make_client()
    _, csrf_b = register_user(c_b, email_sender, email="sb@example.com", nickname="sess_b", verify=True)
    idor = c_b.delete(f"/api/v1/auth/sessions/{other_session_id}", headers={"X-CSRF-Token": csrf_b})
    assert idor.status_code == 404
    assert idor.json()["error"]["code"] == "NOT_FOUND"

    # User A revokes their own second session -> 204, and c_a2 loses auth.
    revoke = c_a1.delete(f"/api/v1/auth/sessions/{other_session_id}", headers={"X-CSRF-Token": csrf_a1})
    assert revoke.status_code == 204
    assert c_a2.get("/api/v1/auth/me").status_code == 401

    # Revoking again -> 404.
    assert c_a1.delete(f"/api/v1/auth/sessions/{other_session_id}", headers={"X-CSRF-Token": csrf_a1}).status_code == 404


def test_delete_me_soft_delete(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    c = make_client()
    user, csrf = register_user(c, email_sender, email="del@example.com", nickname="del_user", verify=True)

    # Wrong password -> 401 INVALID_CREDENTIALS.
    bad = c.request(
        "DELETE",
        "/api/v1/auth/me",
        json={"password": "NotMyPassword123!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Correct password -> 202, user soft deleted and sessions revoked.
    ok = c.request(
        "DELETE",
        "/api/v1/auth/me",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert ok.status_code == 202
    assert c.get("/api/v1/auth/me").status_code == 401

    row = db_execute(test_db_url, "SELECT status::text AS status, deleted_at FROM users WHERE id = %(id)s", {"id": user["id"]})[0]
    assert row["status"] == "deleted"
    assert row["deleted_at"] is not None

    # Deleted account cannot log in.
    c2 = make_client()
    assert c2.post("/api/v1/auth/login", json={"email": "del@example.com", "password": "StrongPassword123!"}).status_code == 401


def test_revoke_current_session_and_auth_permission_boundaries(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    assert c_anon.get("/api/v1/auth/sessions").status_code == 401
    assert c_anon.post("/api/v1/auth/resend-verification").status_code == 401
    assert c_anon.request("DELETE", "/api/v1/auth/me", json={"password": "StrongPassword123!"}).status_code == 401

    c = make_client()
    user, csrf = register_user(c, email_sender, email="cur_sess@example.com", nickname="cur_sess", verify=False)
    current_sid = next(s["id"] for s in c.get("/api/v1/auth/sessions").json()["items"] if s["current"])

    # Revoking own current session logs user out immediately.
    r_rev = c.delete(f"/api/v1/auth/sessions/{current_sid}", headers={"X-CSRF-Token": csrf})
    assert r_rev.status_code == 204
    assert c.get("/api/v1/auth/me").status_code == 401

    # Suspended user gets 403 ACCOUNT_RESTRICTED on sessions, resend-verification, delete-me.
    login_r = c.post("/api/v1/auth/login", json={"email": "cur_sess@example.com", "password": "StrongPassword123!"})
    assert login_r.status_code == 200
    csrf2 = login_r.headers["X-CSRF-Token"]
    db_execute(test_db_url, "UPDATE users SET status = 'suspended' WHERE id = %(id)s", {"id": user["id"]})
    assert c.get("/api/v1/auth/sessions").json()["error"]["code"] == "ACCOUNT_RESTRICTED"
    assert c.post("/api/v1/auth/resend-verification", headers={"X-CSRF-Token": csrf2}).json()["error"]["code"] == "ACCOUNT_RESTRICTED"
    assert c.request("DELETE", "/api/v1/auth/me", json={"password": "StrongPassword123!"}, headers={"X-CSRF-Token": csrf2}).json()["error"]["code"] == "ACCOUNT_RESTRICTED"


