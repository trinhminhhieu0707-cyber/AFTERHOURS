"""Tests for Idempotency-Key, Rate Limits (429 + Retry-After), and CSRF enforcement."""
from __future__ import annotations

from datetime import datetime, timezone

from tests.conftest import CaptureEmailSender, db_execute, insert_similar_impression, register_user


def test_post_idempotency_key_deduplicates_within_24h(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    c1 = make_client()
    user1, csrf1 = register_user(c1, email_sender, email="idem1@example.com", nickname="idem_one", verify=True)

    c2 = make_client()
    _, csrf2 = register_user(c2, email_sender, email="idem2@example.com", nickname="idem_two", verify=True)

    key = "post-idem-key-001"
    r1 = c1.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Idempotent story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf1, "Idempotency-Key": key},
    )
    assert r1.status_code == 201

    r2 = c1.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Idempotent story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf1, "Idempotency-Key": key},
    )
    assert r2.status_code == 201
    assert r2.json() == r1.json()

    # Only 1 post row exists for user1, and idempotency_keys stores status_code separately from body.
    rows1 = db_execute(test_db_url, "SELECT id FROM posts WHERE user_id = %(uid)s", {"uid": user1["id"]})
    assert len(rows1) == 1

    idem_row = db_execute(
        test_db_url,
        "SELECT status_code, response_json FROM idempotency_keys WHERE user_id = %(uid)s AND key = %(k)s",
        {"uid": user1["id"], "k": key},
    )[0]
    assert idem_row["status_code"] == 201
    assert idem_row["response_json"] == r1.json()
    assert "status_code" not in idem_row["response_json"]

    # Another user using the same key gets their own distinct post.
    r_other = c2.post(
        "/api/v1/posts",
        json={"type": "story", "content": "User 2 story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf2, "Idempotency-Key": key},
    )
    assert r_other.status_code == 201
    assert r_other.json()["id"] != r1.json()["id"]

    # Expired idempotency key (> 24h old) allows fresh creation.
    db_execute(
        test_db_url,
        "UPDATE idempotency_keys SET created_at = now() - interval '25 hours' WHERE user_id = %(uid)s AND key = %(k)s",
        {"uid": user1["id"], "k": key},
    )
    r3 = c1.post(
        "/api/v1/posts",
        json={"type": "story", "content": "New story after 24h", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf1, "Idempotency-Key": key},
    )
    assert r3.status_code == 201
    assert r3.json()["id"] != r1.json()["id"]


def test_rate_limits_return_429_with_retry_after(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    # 1. Login rate limit: 5 / 15 min / (IP + email) — even failed logins count!
    c = make_client()
    register_user(c, email_sender, email="rl_login@example.com", nickname="rl_login", verify=True)

    c_attacker = make_client()
    for _ in range(5):
        r = c_attacker.post(
            "/api/v1/auth/login",
            json={"email": "rl_login@example.com", "password": "WrongPassword123!"},
        )
        assert r.status_code == 401

    r_limited = c_attacker.post(
        "/api/v1/auth/login",
        json={"email": "rl_login@example.com", "password": "StrongPassword123!"},
    )
    assert r_limited.status_code == 429
    assert r_limited.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_limited.headers["Retry-After"]) >= 1

    # 2. Forgot password rate limit: 3 / hour / email.
    for _ in range(3):
        assert c_attacker.post("/api/v1/auth/forgot-password", json={"email": "fp@example.com"}).status_code == 202
    r_fp = c_attacker.post("/api/v1/auth/forgot-password", json={"email": "fp@example.com"})
    assert r_fp.status_code == 429
    assert r_fp.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_fp.headers["Retry-After"]) >= 1

    # 3. Post creation rate limit: 10 / day / user.
    c_post = make_client()
    _, csrf_post = register_user(c_post, email_sender, email="rl_post@example.com", nickname="rl_post", verify=True)
    for i in range(10):
        rp = c_post.post(
            "/api/v1/posts",
            json={"type": "story", "content": f"Post {i}", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_post},
        )
        assert rp.status_code == 201
    rp_11 = c_post.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Post 11", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_post},
    )
    assert rp_11.status_code == 429
    assert rp_11.json()["error"]["code"] == "RATE_LIMITED"
    assert int(rp_11.headers["Retry-After"]) >= 1

    # 4. Register rate limit: 5 / hour / IP (already registered 2 users from testclient IP; 3 more succeed, 6th fails).
    for i in range(3):
        c_reg = make_client()
        rr = c_reg.post(
            "/api/v1/auth/register",
            json={
                "email": f"ipreg{i}@example.com",
                "password": "ValidPassword123!",
                "nickname": f"ipreg_{i}",
                "confirm_18": True,
                "terms_version": "v1",
            },
        )
        assert rr.status_code == 201
    c_reg_over = make_client()
    rr_over = c_reg_over.post(
        "/api/v1/auth/register",
        json={
            "email": "ipreg_over@example.com",
            "password": "ValidPassword123!",
            "nickname": "ipreg_over",
            "confirm_18": True,
            "terms_version": "v1",
        },
    )
    assert rr_over.status_code == 429
    assert rr_over.json()["error"]["code"] == "RATE_LIMITED"
    assert int(rr_over.headers["Retry-After"]) >= 1


def test_csrf_required_on_all_authenticated_write_endpoints(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="csrf_a@example.com", nickname="csrf_a", verify=True)

    c_b = make_client()
    _, csrf_b = register_user(c_b, email_sender, email="csrf_b@example.com", nickname="csrf_b", verify=True)

    post_a = c_a.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Owned by A", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()

    # Using missing CSRF or another user's CSRF token MUST fail with 403 FORBIDDEN.
    bad_headers_cases = [{}, {"X-CSRF-Token": "tampered"}, {"X-CSRF-Token": csrf_b}]
    for hdrs in bad_headers_cases:
        assert c_a.patch("/api/v1/profiles/me", json={"bio": "x"}, headers=hdrs).status_code == 403
        assert c_a.post("/api/v1/posts", json={"type": "story", "content": "x"}, headers=hdrs).status_code == 403
        assert c_a.delete(f"/api/v1/posts/{post_a['id']}", headers=hdrs).status_code == 403
        assert c_a.post(f"/api/v1/posts/{post_a['id']}/block-author", headers=hdrs).status_code == 403
        assert (
            c_a.post(
                "/api/v1/reports",
                json={"target_type": "post", "target_id": post_a["id"], "reason": "spam"},
                headers=hdrs,
            ).status_code
            == 403
        )
        assert c_a.post("/api/v1/auth/resend-verification", headers=hdrs).status_code == 403
        assert c_a.post("/api/v1/auth/logout", headers=hdrs).status_code == 403
        assert c_a.request("DELETE", "/api/v1/auth/me", json={"password": "StrongPassword123!"}, headers=hdrs).status_code == 403


def test_remaining_rate_limits_and_no_secret_leak_in_validation_errors(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="rl_more_a@example.com", nickname="rl_more_a", verify=False)

    # Resend verification rate limit: 3 / hour / user -> 4th gets 429 + Retry-After.
    for _ in range(3):
        assert c_a.post("/api/v1/auth/resend-verification", headers={"X-CSRF-Token": csrf_a}).status_code == 202
    r_resend_4 = c_a.post("/api/v1/auth/resend-verification", headers={"X-CSRF-Token": csrf_a})
    assert r_resend_4.status_code == 429
    assert r_resend_4.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_resend_4.headers["Retry-After"]) >= 1

    # Report rate limit: pre-seed current daily bucket to 20 -> next report gets 429 + Retry-After.
    day_window = datetime.fromtimestamp(
        (int(datetime.now(timezone.utc).timestamp()) // 86400) * 86400, tz=timezone.utc
    )
    db_execute(
        test_db_url,
        "INSERT INTO rate_limits (bucket, window_start, count) VALUES (%(b)s, %(w)s, 20)",
        {"b": f"report_create:{user_a['id']}", "w": day_window},
    )
    r_rep = c_a.post(
        "/api/v1/reports",
        json={"target_type": "post", "target_id": "00000000-0000-0000-0000-000000000000", "reason": "spam"},
        headers={"X-CSRF-Token": csrf_a},
    )
    assert r_rep.status_code == 429
    assert r_rep.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_rep.headers["Retry-After"]) >= 1

    # Session general rate limit: pre-seed current 1-minute bucket to 120 -> next call gets 429 + Retry-After.
    sess_id = db_execute(
        test_db_url,
        "SELECT id FROM sessions WHERE user_id = %(uid)s AND revoked_at IS NULL",
        {"uid": user_a["id"]},
    )[0]["id"]
    min_window = datetime.fromtimestamp(
        (int(datetime.now(timezone.utc).timestamp()) // 60) * 60, tz=timezone.utc
    )
    db_execute(
        test_db_url,
        """
        INSERT INTO rate_limits (bucket, window_start, count)
        VALUES (%(b)s, %(w)s, 120)
        ON CONFLICT (bucket, window_start) DO UPDATE SET count = 120
        """,
        {"b": f"session:{sess_id}", "w": min_window},
    )
    r_sess = c_a.get("/api/v1/topics")
    assert r_sess.status_code == 429
    assert r_sess.json()["error"]["code"] == "RATE_LIMITED"
    assert int(r_sess.headers["Retry-After"]) >= 1

    # Validation errors must NOT echo raw sensitive inputs (passwords or user post text).
    c_anon = make_client()
    secret_pw = "tiny_pw"
    r_val = c_anon.post(
        "/api/v1/auth/register",
        json={
            "email": "leak@example.com",
            "password": secret_pw,
            "nickname": "leak_check",
            "confirm_18": True,
            "terms_version": "v1",
        },
    )
    assert r_val.status_code == 400
    assert r_val.json()["error"]["code"] == "VALIDATION_ERROR"
    assert secret_pw not in r_val.text


