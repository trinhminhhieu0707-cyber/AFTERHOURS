"""Phase 2 MFA tests: RFC 6238 vectors, AES-256-GCM AAD binding, endpoints, rate limit, no-log/idempotency, CLI scripts."""
from __future__ import annotations

import base64
import time
from uuid import uuid4

import psycopg
import pyotp
import pytest
from cryptography.exceptions import InvalidTag

from app.core.idempotency import save_idempotency
from app.core.mfa import (
    decrypt_totp_secret,
    encrypt_totp_secret,
    generate_totp_secret,
    resolve_mfa_key,
    verify_totp_code,
)
from app.main import create_app
from app.scripts.create_staff import create_staff_account
from app.scripts.reset_mfa import reset_user_mfa
from tests.conftest import CaptureEmailSender, db_execute, register_user


def test_rfc6238_sha1_official_test_vectors():
    """Verify pyotp-backed TOTP against official RFC 6238 Appendix B SHA-1 test vectors (6-digit tail)."""
    # Official RFC 6238 SHA-1 seed: ASCII "12345678901234567890"
    secret_b32 = base64.b32encode(b"12345678901234567890").decode("ascii")
    vectors = [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ]
    for timestamp, expected_code in vectors:
        step = verify_totp_code(secret_b32, expected_code, now_timestamp=float(timestamp), valid_window=0)
        assert step == timestamp // 30
        # Replay at same step MUST fail.
        assert verify_totp_code(secret_b32, expected_code, last_used_step=step, now_timestamp=float(timestamp), valid_window=0) is None
        # Wrong code MUST fail.
        assert verify_totp_code(secret_b32, "000000", now_timestamp=float(timestamp), valid_window=0) is None


def test_aes_gcm_aad_blocks_ciphertext_swap_between_users():
    key = resolve_mfa_key("ab" * 32, app_env="production", require_explicit=True)
    user_a = uuid4()
    user_b = uuid4()
    secret = generate_totp_secret()

    enc = encrypt_totp_secret(secret, user_id=user_a, key=key)
    assert decrypt_totp_secret(enc.ciphertext, enc.nonce, user_id=user_a, key=key) == secret

    # Swapping ciphertext to another user's AAD MUST fail authentication tag verification.
    with pytest.raises(InvalidTag):
        decrypt_totp_secret(enc.ciphertext, enc.nonce, user_id=user_b, key=key)


def test_mfa_setup_confirm_verify_disable_audit_and_rate_limit(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c = make_client()
    user, csrf = register_user(c, email_sender, email="mfa_user@example.com", nickname="mfa_user", verify=True)

    # Wrong password on setup -> 401 INVALID_CREDENTIALS.
    r_bad_pw = c.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "WrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_bad_pw.status_code == 401
    assert r_bad_pw.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # First setup succeeds (pending), returns secret + otpauth_uri + Cache-Control: no-store.
    r_s1 = c.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_s1.status_code == 200
    assert r_s1.headers.get("cache-control") == "no-store"
    secret1 = r_s1.json()["secret"]
    assert r_s1.json()["otpauth_uri"].startswith("otpauth://totp/")

    # Calling setup again while still pending replaces the pending secret cleanly.
    r_s2 = c.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_s2.status_code == 200
    secret2 = r_s2.json()["secret"]
    assert secret2 != secret1

    # Wrong OTP on confirm -> 401 INVALID_CREDENTIALS + audit log.
    r_bad_otp = c.post(
        "/api/v1/auth/mfa/confirm",
        json={"code": "000000"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_bad_otp.status_code == 401
    assert r_bad_otp.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Confirm with valid OTP for secret2 -> 204, /auth/me reflects mfa_enabled=True & mfa_verified=True.
    valid_code = pyotp.TOTP(secret2).now()
    r_conf = c.post(
        "/api/v1/auth/mfa/confirm",
        json={"code": valid_code},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_conf.status_code == 204

    me = c.get("/api/v1/auth/me").json()
    assert me["mfa_enabled"] is True
    assert me["mfa_verified"] is True

    # Setup again after confirmed -> 409 ACTION_NOT_ALLOWED (does NOT overwrite secret).
    r_s3 = c.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_s3.status_code == 409
    assert r_s3.json()["error"]["code"] == "ACTION_NOT_ALLOWED"

    # Replaying the exact same OTP step on /verify -> 401 INVALID_CREDENTIALS.
    r_replay = c.post(
        "/api/v1/auth/mfa/verify",
        json={"code": valid_code},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_replay.status_code == 401
    assert r_replay.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Simulate previous step so current step is fresh -> /verify succeeds with 200.
    db_execute(
        test_db_url,
        "UPDATE user_mfa SET last_used_step = last_used_step - 2 WHERE user_id = %(uid)s",
        {"uid": user["id"]},
    )
    r_ver = c.post(
        "/api/v1/auth/mfa/verify",
        json={"code": pyotp.TOTP(secret2).now()},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_ver.status_code == 200
    assert "mfa_verified_at" in r_ver.json() and "expires_at" in r_ver.json()

    # Shared rate limit (5 / 15m / user across confirm + verify): we used 4 attempts above,
    # 5th succeeds/fails normally, 6th MUST return 429 RATE_LIMITED + Retry-After.
    r_5 = c.post("/api/v1/auth/mfa/verify", json={"code": "111111"}, headers={"X-CSRF-Token": csrf})
    assert r_5.status_code == 401
    r_6 = c.post("/api/v1/auth/mfa/verify", json={"code": "111111"}, headers={"X-CSRF-Token": csrf})
    assert r_6.status_code == 429
    assert r_6.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_6.headers["Retry-After"]) >= 1

    # Verify audit logs recorded for setup, confirm_failed, confirm, verify_failed, verify.
    actions = [
        r["action"]
        for r in db_execute(
            test_db_url,
            "SELECT action FROM audit_logs WHERE actor_id = %(uid)s ORDER BY id ASC",
            {"uid": user["id"]},
        )
    ]
    assert "auth.mfa_setup" in actions
    assert "auth.mfa_confirm_failed" in actions
    assert "auth.mfa_confirm" in actions
    assert "auth.mfa_verify_failed" in actions
    assert "auth.mfa_verify" in actions

    # Clear OTP rate limit bucket to test member /disable.
    db_execute(test_db_url, "DELETE FROM rate_limits WHERE bucket LIKE %(pat)s", {"pat": "mfa_otp:%"})
    db_execute(test_db_url, "UPDATE user_mfa SET last_used_step = last_used_step - 2 WHERE user_id = %(uid)s", {"uid": user["id"]})
    r_dis = c.post(
        "/api/v1/auth/mfa/disable",
        json={"password": "StrongPassword123!", "code": pyotp.TOTP(secret2).now()},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_dis.status_code == 204
    assert c.get("/api/v1/auth/me").json()["mfa_enabled"] is False
    dis_actions = [r["action"] for r in db_execute(test_db_url, "SELECT action FROM audit_logs WHERE action = 'auth.mfa_disable'")]
    assert len(dis_actions) == 1


def test_sensitive_mfa_bodies_never_stored_in_idempotency_or_leaked_in_errors(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c = make_client()
    user, csrf = register_user(c, email_sender, email="nolog@example.com", nickname="nolog_user", verify=True)

    # Idempotency guard MUST refuse to store /auth/mfa/setup or bodies with secret/password/code.
    with psycopg.connect(test_db_url) as conn:
        with conn.cursor() as cur:
            save_idempotency(
                cur,
                user_id=user["id"],
                endpoint="POST /api/v1/auth/mfa/setup",
                key="k1",
                status_code=200,
                body={"secret": "SUPERSECRET", "otpauth_uri": "otpauth://totp/x"},
            )
            save_idempotency(
                cur,
                user_id=user["id"],
                endpoint="POST /api/v1/other",
                key="k2",
                status_code=200,
                body={"password": "MySecretPassword123!"},
            )
        conn.commit()
    assert db_execute(test_db_url, "SELECT * FROM idempotency_keys") == []

    # Validation errors on MFA endpoints must never echo raw password or code values.
    r_val = c.post(
        "/api/v1/auth/mfa/verify",
        json={"code": "123"},  # too short -> 400 VALIDATION_ERROR
        headers={"X-CSRF-Token": csrf},
    )
    assert r_val.status_code == 400
    assert "123" not in r_val.text


def test_cli_reset_mfa_and_create_staff_and_production_key_enforcement(
    make_client,
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    # Production app MUST refuse to start if MFA_ENCRYPTION_KEY is missing.
    with pytest.raises(RuntimeError, match="MFA_ENCRYPTION_KEY"):
        create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="auto",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                MFA_ENCRYPTION_KEY="",
            ),
            email_sender=email_sender,
        )

    # create_staff MUST refuse if MFA_ENCRYPTION_KEY is missing.
    with pytest.raises(RuntimeError, match="MFA_ENCRYPTION_KEY"):
        create_staff_account(
            test_db_url,
            email="staff1@example.com",
            nickname="staff_one",
            role="moderator",
            password="StaffPassword123!",
            mfa_encryption_key="",
        )

    # create_staff succeeds with explicit key -> email_verified=true, mfa_enabled=false.
    staff_id = create_staff_account(
        test_db_url,
        email="staff_mod@example.com",
        nickname="staff_mod",
        role="moderator",
        password="StaffPassword123!",
        mfa_encryption_key="cd" * 32,
    )
    c_mod = make_client()
    r_login = c_mod.post("/api/v1/auth/login", json={"email": "staff_mod@example.com", "password": "StaffPassword123!"})
    assert r_login.status_code == 200
    csrf_mod = r_login.headers["X-CSRF-Token"]

    # Before setting up MFA, moderator gets 403 MFA_REQUIRED on /moderation/cases!
    r_no_mfa = c_mod.get("/api/v1/moderation/cases")
    assert r_no_mfa.status_code == 403
    assert r_no_mfa.json()["error"]["code"] == "MFA_REQUIRED"

    # Complete setup + confirm -> moderator can now access /moderation/cases, and CANNOT self-disable MFA.
    secret = c_mod.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StaffPassword123!"},
        headers={"X-CSRF-Token": csrf_mod},
    ).json()["secret"]
    assert (
        c_mod.post(
            "/api/v1/auth/mfa/confirm",
            json={"code": pyotp.TOTP(secret).now()},
            headers={"X-CSRF-Token": csrf_mod},
        ).status_code
        == 204
    )
    assert c_mod.get("/api/v1/moderation/cases").status_code == 200
    assert (
        c_mod.post(
            "/api/v1/auth/mfa/disable",
            json={"password": "StaffPassword123!", "code": pyotp.TOTP(secret).now()},
            headers={"X-CSRF-Token": csrf_mod},
        ).status_code
        == 403
    )

    # CLI reset_mfa clears user_mfa, sets mfa_enabled=false, revokes all sessions, writes audit_logs!
    reset_uid = reset_user_mfa(test_db_url, "staff_mod@example.com")
    assert reset_uid == staff_id
    assert c_mod.get("/api/v1/auth/me").status_code == 401
    assert db_execute(test_db_url, "SELECT * FROM user_mfa WHERE user_id = %(uid)s", {"uid": staff_id}) == []
    u_row = db_execute(test_db_url, "SELECT mfa_enabled FROM users WHERE id = %(uid)s", {"uid": staff_id})[0]
    assert u_row["mfa_enabled"] is False
    reset_logs = db_execute(
        test_db_url,
        "SELECT action FROM audit_logs WHERE resource_id = %(uid)s AND action = 'auth.mfa_reset'",
        {"uid": staff_id},
    )
    assert len(reset_logs) == 1


def test_mfa_endpoints_full_permission_csrf_and_error_matrix(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    assert c_anon.post("/api/v1/auth/mfa/setup", json={"password": "x"}).status_code == 401
    assert c_anon.post("/api/v1/auth/mfa/confirm", json={"code": "123456"}).status_code == 401
    assert c_anon.post("/api/v1/auth/mfa/verify", json={"code": "123456"}).status_code == 401
    assert c_anon.post("/api/v1/auth/mfa/disable", json={"password": "x", "code": "123456"}).status_code == 401

    c = make_client()
    _, csrf = register_user(c, email_sender, email="mfa_mat@example.com", nickname="mfa_mat", verify=True)

    # Missing CSRF -> 403 FORBIDDEN on all 4 MFA endpoints.
    assert c.post("/api/v1/auth/mfa/setup", json={"password": "StrongPassword123!"}).status_code == 403
    assert c.post("/api/v1/auth/mfa/confirm", json={"code": "123456"}).status_code == 403
    assert c.post("/api/v1/auth/mfa/verify", json={"code": "123456"}).status_code == 403
    assert c.post("/api/v1/auth/mfa/disable", json={"password": "StrongPassword123!", "code": "123456"}).status_code == 403

    # Before setup: confirm -> 400 VALIDATION_ERROR, verify -> 403 MFA_REQUIRED, disable -> 400 VALIDATION_ERROR.
    r_conf_before = c.post("/api/v1/auth/mfa/confirm", json={"code": "123456"}, headers={"X-CSRF-Token": csrf})
    assert r_conf_before.status_code == 400
    assert r_conf_before.json()["error"]["code"] == "VALIDATION_ERROR"

    r_ver_before = c.post("/api/v1/auth/mfa/verify", json={"code": "123456"}, headers={"X-CSRF-Token": csrf})
    assert r_ver_before.status_code == 403
    assert r_ver_before.json()["error"]["code"] == "MFA_REQUIRED"

    r_dis_before = c.post(
        "/api/v1/auth/mfa/disable",
        json={"password": "StrongPassword123!", "code": "123456"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_dis_before.status_code == 400
    assert r_dis_before.json()["error"]["code"] == "VALIDATION_ERROR"

    # After confirmed: confirm again -> 409 ACTION_NOT_ALLOWED; disable with wrong password or wrong OTP -> 401.
    secret = c.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    ).json()["secret"]
    assert c.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(secret).now()}, headers={"X-CSRF-Token": csrf}).status_code == 204
    r_conf_again = c.post("/api/v1/auth/mfa/confirm", json={"code": "123456"}, headers={"X-CSRF-Token": csrf})
    assert r_conf_again.status_code == 409
    assert r_conf_again.json()["error"]["code"] == "ACTION_NOT_ALLOWED"

    db_execute(test_db_url, "DELETE FROM rate_limits WHERE bucket LIKE %(pat)s", {"pat": "mfa_otp:%"})
    r_dis_bad_pw = c.post(
        "/api/v1/auth/mfa/disable",
        json={"password": "WrongPassword123!", "code": "123456"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_dis_bad_pw.status_code == 401
    assert r_dis_bad_pw.json()["error"]["code"] == "INVALID_CREDENTIALS"

    r_dis_bad_otp = c.post(
        "/api/v1/auth/mfa/disable",
        json={"password": "StrongPassword123!", "code": "000000"},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_dis_bad_otp.status_code == 401
    assert r_dis_bad_otp.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Dedicated rate limit 10/hour/user on POST /auth/mfa/setup -> 11th returns 429 + Retry-After.
    from datetime import datetime, timezone

    c_rl = make_client()
    user_rl, csrf_rl = register_user(c_rl, email_sender, email="mfa_setup_rl@example.com", nickname="mfa_setup_rl", verify=True)
    hour_window = datetime.fromtimestamp(
        (int(datetime.now(timezone.utc).timestamp()) // 3600) * 3600, tz=timezone.utc
    )
    db_execute(
        test_db_url,
        "INSERT INTO rate_limits (bucket, window_start, count) VALUES (%(b)s, %(w)s, 10) ON CONFLICT (bucket, window_start) DO UPDATE SET count = 10",
        {"b": f"mfa_setup:{user_rl['id']}", "w": hour_window},
    )
    r_setup_rl = c_rl.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf_rl},
    )
    assert r_setup_rl.status_code == 429
    assert r_setup_rl.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_setup_rl.headers["Retry-After"]) >= 1


