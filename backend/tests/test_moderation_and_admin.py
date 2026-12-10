"""Phase 2 tests for /api/v1/moderation/* and /api/v1/admin/* (MFA windows, audit logs, sanctions, conflict of interest, LAST_ADMIN)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import psycopg
import pyotp
import pytest

from app.core.jobs import JOB_EMBED_POST
from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_post_with_status,
    insert_thread_and_message,
    register_user,
)


def _promote_and_enable_mfa(
    tc,
    email_sender: CaptureEmailSender,
    test_db_url: str,
    *,
    email: str,
    nickname: str,
    role: str,
) -> tuple[dict, str, str]:
    user, csrf = register_user(tc, email_sender, email=email, nickname=nickname, verify=True)
    db_execute(
        test_db_url,
        "UPDATE users SET role = %(role)s::user_role WHERE id = %(uid)s",
        {"role": role, "uid": user["id"]},
    )
    secret = tc.post(
        "/api/v1/auth/mfa/setup",
        json={"password": "StrongPassword123!"},
        headers={"X-CSRF-Token": csrf},
    ).json()["secret"]
    r_conf = tc.post(
        "/api/v1/auth/mfa/confirm",
        json={"code": pyotp.TOTP(secret).now()},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_conf.status_code == 204
    return user, csrf, secret


def test_moderation_and_admin_mfa_windows_and_role_guards(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    assert c_anon.get("/api/v1/moderation/cases").status_code == 401
    assert c_anon.get("/api/v1/admin/users").status_code == 401

    # Regular member gets 403 FORBIDDEN on both /moderation and /admin.
    c_mem = make_client()
    register_user(c_mem, email_sender, email="mem_guard@example.com", nickname="mem_guard", verify=True)
    assert c_mem.get("/api/v1/moderation/cases").json()["error"]["code"] == "FORBIDDEN"
    assert c_mem.get("/api/v1/admin/users").json()["error"]["code"] == "FORBIDDEN"

    # Moderator: allowed within 8h, rejected (>8h) with 403 MFA_REQUIRED, never allowed on /admin (403 FORBIDDEN).
    c_mod = make_client()
    mod_user, _, _ = _promote_and_enable_mfa(
        c_mod, email_sender, test_db_url, email="mod_win@example.com", nickname="mod_win", role="moderator"
    )
    assert c_mod.get("/api/v1/moderation/cases").status_code == 200
    assert c_mod.get("/api/v1/admin/users").json()["error"]["code"] == "FORBIDDEN"

    # Age moderator's mfa_verified_at to 9 hours ago -> 403 MFA_REQUIRED.
    db_execute(
        test_db_url,
        "UPDATE sessions SET mfa_verified_at = now() - interval '9 hours' WHERE user_id = %(uid)s",
        {"uid": mod_user["id"]},
    )
    r_mod_exp = c_mod.get("/api/v1/moderation/cases")
    assert r_mod_exp.status_code == 403
    assert r_mod_exp.json()["error"]["code"] == "MFA_REQUIRED"
    assert c_mod.get("/api/v1/auth/me").json()["mfa_verified"] is False

    # Admin: allowed within 15m; at 20m ago -> allowed on /moderation (<=8h), rejected on /admin (>15m -> 403 MFA_REQUIRED)!
    c_adm = make_client()
    adm_user, _, _ = _promote_and_enable_mfa(
        c_adm, email_sender, test_db_url, email="adm_win@example.com", nickname="adm_win", role="admin"
    )
    assert c_adm.get("/api/v1/admin/users").status_code == 200

    db_execute(
        test_db_url,
        "UPDATE sessions SET mfa_verified_at = now() - interval '20 minutes' WHERE user_id = %(uid)s",
        {"uid": adm_user["id"]},
    )
    assert c_adm.get("/api/v1/moderation/cases").status_code == 200
    r_adm_exp = c_adm.get("/api/v1/admin/users")
    assert r_adm_exp.status_code == 403
    assert r_adm_exp.json()["error"]["code"] == "MFA_REQUIRED"
    assert c_adm.get("/api/v1/auth/me").json()["mfa_verified"] is False

    # Suspended staff account gets 403 ACCOUNT_RESTRICTED.
    db_execute(test_db_url, "UPDATE users SET status = 'suspended' WHERE id = %(uid)s", {"uid": adm_user["id"]})
    assert c_adm.get("/api/v1/moderation/cases").json()["error"]["code"] == "ACCOUNT_RESTRICTED"


def test_moderation_case_view_audit_anonymity_claim_conflict_sanction_limits_and_approve_embed(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_author = make_client()
    author, _ = register_user(c_author, email_sender, email="case_author@example.com", nickname="secret_case_nick", verify=True)

    c_mod1 = make_client()
    mod1, csrf_m1, _ = _promote_and_enable_mfa(
        c_mod1, email_sender, test_db_url, email="mod1@example.com", nickname="mod_one", role="moderator"
    )
    c_mod2 = make_client()
    _, csrf_m2, _ = _promote_and_enable_mfa(
        c_mod2, email_sender, test_db_url, email="mod2@example.com", nickname="mod_two", role="moderator"
    )

    # Create an in_review post + ai_flag moderation case.
    pid = insert_post_with_status(
        test_db_url,
        user_id=author["id"],
        status="in_review",
        content="Borderline post needing human review.",
        is_anonymous=True,
    )
    case_id = db_execute(
        test_db_url,
        """
        INSERT INTO moderation_cases (source, target_post_id, priority)
        VALUES ('ai_flag', %(pid)s, 2)
        RETURNING id
        """,
        {"pid": pid},
    )[0]["id"]

    # Missing case -> 404 NOT_FOUND.
    assert c_mod1.get(f"/api/v1/moderation/cases/{uuid4()}").status_code == 404

    # List cases includes the open case.
    q = c_mod1.get("/api/v1/moderation/cases?status=open&priority=2")
    assert q.status_code == 200
    assert any(item["id"] == str(case_id) for item in q.json()["items"])

    # View case detail: NO author email/nickname/raw user_id exposed; mod.view_content audit log written!
    detail = c_mod1.get(f"/api/v1/moderation/cases/{case_id}")
    assert detail.status_code == 200
    d_body = detail.json()
    assert d_body["target"]["id"] == str(pid)
    assert d_body["author_ref"]["ref"].startswith("author_")
    assert "case_author@example.com" not in detail.text
    assert "secret_case_nick" not in detail.text
    assert author["id"] not in detail.text

    view_logs = db_execute(
        test_db_url,
        "SELECT actor_id, action, resource_id FROM audit_logs WHERE action = 'mod.view_content' AND resource_id = %(cid)s",
        {"cid": case_id},
    )
    assert len(view_logs) == 1
    assert str(view_logs[0]["actor_id"]) == mod1["id"]

    # Claim: mod1 claims -> 200; mod2 claiming same case -> 409 CASE_ALREADY_CLAIMED.
    assert c_mod1.post(f"/api/v1/moderation/cases/{case_id}/claim", headers={"X-CSRF-Token": csrf_m1}).json() == {
        "assigned_to": mod1["id"]
    }
    r_claim2 = c_mod2.post(f"/api/v1/moderation/cases/{case_id}/claim", headers={"X-CSRF-Token": csrf_m2})
    assert r_claim2.status_code == 409
    assert r_claim2.json()["error"]["code"] == "CASE_ALREADY_CLAIMED"

    # Moderator sanction limits: ban -> 403 FORBIDDEN; suspension > 7 days -> 403 FORBIDDEN.
    r_ban = c_mod1.post(
        f"/api/v1/moderation/cases/{case_id}/resolve",
        json={
            "resolution": "sanctioned",
            "note": "Trying to ban",
            "sanction": {"type": "ban", "reason": "severe"},
        },
        headers={"X-CSRF-Token": csrf_m1},
    )
    assert r_ban.status_code == 403
    assert r_ban.json()["error"]["code"] == "FORBIDDEN"

    r_long_susp = c_mod1.post(
        f"/api/v1/moderation/cases/{case_id}/resolve",
        json={
            "resolution": "sanctioned",
            "note": "Too long suspension",
            "sanction": {
                "type": "suspension",
                "reason": "10 days",
                "ends_at": (datetime.now(timezone.utc) + timedelta(days=10)).isoformat(),
            },
        },
        headers={"X-CSRF-Token": csrf_m1},
    )
    assert r_long_susp.status_code == 403
    assert r_long_susp.json()["error"]["code"] == "FORBIDDEN"

    # Resolve approved -> post transitions to published AND embed_post job is enqueued!
    r_app = c_mod1.post(
        f"/api/v1/moderation/cases/{case_id}/resolve",
        json={"resolution": "approved", "note": "False positive, safe to publish."},
        headers={"X-CSRF-Token": csrf_m1},
    )
    assert r_app.status_code == 200
    assert r_app.json()["status"] == "resolved"
    assert r_app.json()["resolution"] == "approved"

    p_row = db_execute(test_db_url, "SELECT status::text AS status, published_at FROM posts WHERE id = %(pid)s", {"pid": pid})[0]
    assert p_row["status"] == "published"
    assert p_row["published_at"] is not None

    embed_jobs = db_execute(
        test_db_url,
        "SELECT type, idempotency_key FROM jobs WHERE type = %(t)s AND idempotency_key = %(k)s",
        {"t": JOB_EMBED_POST, "k": f"embed_post:{pid}"},
    )
    assert len(embed_jobs) == 1

    # Resolving or escalating an already-resolved case -> 409 CASE_ALREADY_RESOLVED.
    assert (
        c_mod1.post(
            f"/api/v1/moderation/cases/{case_id}/resolve",
            json={"resolution": "dismissed", "note": "duplicate"},
            headers={"X-CSRF-Token": csrf_m1},
        ).json()["error"]["code"]
        == "CASE_ALREADY_RESOLVED"
    )
    assert (
        c_mod1.post(
            f"/api/v1/moderation/cases/{case_id}/escalate",
            json={"note": "too late"},
            headers={"X-CSRF-Token": csrf_m1},
        ).json()["error"]["code"]
        == "CASE_ALREADY_RESOLVED"
    )

    # Conflict of interest: mod1 cannot resolve a case whose target post was authored by mod1!
    mod_own_pid = insert_post_with_status(test_db_url, user_id=mod1["id"], status="in_review", content="Mod's own post")
    own_case_id = db_execute(
        test_db_url,
        "INSERT INTO moderation_cases (source, target_post_id, priority) VALUES ('ai_flag', %(pid)s, 1) RETURNING id",
        {"pid": mod_own_pid},
    )[0]["id"]
    r_coi = c_mod1.post(
        f"/api/v1/moderation/cases/{own_case_id}/resolve",
        json={"resolution": "approved", "note": "self-approve attempt"},
        headers={"X-CSRF-Token": csrf_m1},
    )
    assert r_coi.status_code == 403
    assert r_coi.json()["error"]["code"] == "CONFLICT_OF_INTEREST"

    # Escalate open case succeeds -> status='escalated'.
    r_esc = c_mod2.post(
        f"/api/v1/moderation/cases/{own_case_id}/escalate",
        json={"note": "Needs admin review"},
        headers={"X-CSRF-Token": csrf_m2},
    )
    assert r_esc.status_code == 200
    assert r_esc.json() == {"status": "escalated"}


def test_admin_users_sanctions_role_last_admin_and_audit_logs(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_adm = make_client()
    adm, csrf_adm, _ = _promote_and_enable_mfa(
        c_adm, email_sender, test_db_url, email="boss@example.com", nickname="boss_admin", role="admin"
    )
    c_u = make_client()
    target, _ = register_user(c_u, email_sender, email="target_u@example.com", nickname="target_u", verify=True)

    # List users with filter.
    lu = c_adm.get("/api/v1/admin/users?email=target_u")
    assert lu.status_code == 200
    assert len(lu.json()["items"]) == 1
    assert lu.json()["items"][0]["id"] == target["id"]

    # Missing user -> 404.
    assert c_adm.get(f"/api/v1/admin/users/{uuid4()}").status_code == 404

    # Suspend user -> status=suspended, sessions revoked, user gets 401 on revoked session and 403 on login.
    ends = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    r_susp = c_adm.post(
        f"/api/v1/admin/users/{target['id']}/suspend",
        json={"reason": "Harassment", "ends_at": ends},
        headers={"X-CSRF-Token": csrf_adm},
    )
    assert r_susp.status_code == 200
    assert r_susp.json()["status"] == "suspended"
    assert c_u.get("/api/v1/profiles/me").status_code == 401

    # User detail shows sanction history.
    du = c_adm.get(f"/api/v1/admin/users/{target['id']}")
    assert du.status_code == 200
    assert len(du.json()["sanctions"]) == 1
    assert du.json()["sanctions"][0]["type"] == "suspension"

    # Unsuspend restores active.
    r_unsusp = c_adm.post(
        f"/api/v1/admin/users/{target['id']}/unsuspend",
        json={"reason": "Appeal granted"},
        headers={"X-CSRF-Token": csrf_adm},
    )
    assert r_unsusp.status_code == 200
    assert r_unsusp.json()["status"] == "active"

    # Ban user -> status=banned, sanction with ends_at=None.
    r_ban = c_adm.post(
        f"/api/v1/admin/users/{target['id']}/ban",
        json={"reason": "Severe violation"},
        headers={"X-CSRF-Token": csrf_adm},
    )
    assert r_ban.status_code == 200
    assert r_ban.json()["status"] == "banned"

    # Role change: demoting the LAST active admin -> 409 LAST_ADMIN.
    r_last = c_adm.patch(
        f"/api/v1/admin/users/{adm['id']}/role",
        json={"role": "member"},
        headers={"X-CSRF-Token": csrf_adm},
    )
    assert r_last.status_code == 409
    assert r_last.json()["error"]["code"] == "LAST_ADMIN"

    # Promote target to moderator -> 200.
    r_prom = c_adm.patch(
        f"/api/v1/admin/users/{target['id']}/role",
        json={"role": "moderator"},
        headers={"X-CSRF-Token": csrf_adm},
    )
    assert r_prom.status_code == 200
    assert r_prom.json()["role"] == "moderator"

    # Query audit logs filtered by actor_id and action.
    logs = c_adm.get(f"/api/v1/admin/audit-logs?actor_id={adm['id']}&action=admin.ban_user")
    assert logs.status_code == 200
    assert len(logs.json()["items"]) == 1
    assert logs.json()["items"][0]["resource_id"] == target["id"]

    # Confirm DB immutability trigger on audit_logs prevents UPDATE/DELETE.
    with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
        db_execute(test_db_url, "DELETE FROM audit_logs")


def test_resolve_letter_message_case_and_escalate_to_admin_ban(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_author = make_client()
    author, csrf_a = register_user(c_author, email_sender, email="lm_author@example.com", nickname="lm_author", verify=True)
    c_sender = make_client()
    sender, _ = register_user(c_sender, email_sender, email="lm_sender@example.com", nickname="lm_sender", verify=True)

    c_mod = make_client()
    _, csrf_mod, _ = _promote_and_enable_mfa(
        c_mod, email_sender, test_db_url, email="lm_mod@example.com", nickname="lm_mod", role="moderator"
    )
    c_adm = make_client()
    _, csrf_adm, _ = _promote_and_enable_mfa(
        c_adm, email_sender, test_db_url, email="lm_adm@example.com", nickname="lm_adm", role="admin"
    )

    p1 = insert_post_with_status(test_db_url, user_id=author["id"], status="published", content="Story 1")
    p2 = insert_post_with_status(test_db_url, user_id=author["id"], status="published", content="Story 2")
    p3 = insert_post_with_status(test_db_url, user_id=author["id"], status="published", content="Story 3")

    # Case 1: letter_message in_review with past deliver_at -> approved -> scheduled (deliver_at preserved, thread stays open!).
    tid1, mid1 = insert_thread_and_message(
        test_db_url,
        post_id=p1,
        initiator_id=sender["id"],
        author_id=author["id"],
        thread_status="active",
        msg_status="in_review",
    )
    past_deliver = datetime.now(timezone.utc) - timedelta(minutes=15)
    db_execute(
        test_db_url,
        "UPDATE letter_messages SET deliver_at = %(dt)s WHERE id = %(mid)s",
        {"dt": past_deliver, "mid": mid1},
    )
    cid1 = db_execute(
        test_db_url,
        "INSERT INTO moderation_cases (source, target_message_id, priority) VALUES ('ai_flag', %(mid)s, 2) RETURNING id",
        {"mid": mid1},
    )[0]["id"]

    r_app = c_mod.post(
        f"/api/v1/moderation/cases/{cid1}/resolve",
        json={"resolution": "approved", "note": "Safe letter"},
        headers={"X-CSRF-Token": csrf_mod},
    )
    assert r_app.status_code == 200
    m1 = db_execute(
        test_db_url,
        "SELECT status::text AS status, deliver_at FROM letter_messages WHERE id = %(mid)s",
        {"mid": mid1},
    )[0]
    t1 = db_execute(
        test_db_url,
        "SELECT status::text AS status FROM letter_threads WHERE id = %(tid)s",
        {"tid": tid1},
    )[0]
    assert m1["status"] == "scheduled"
    # deliver_at is NOT recomputed; remains in the past so worker delivers on next pass.
    assert abs((m1["deliver_at"] - past_deliver).total_seconds()) < 1.0
    assert t1["status"] == "active"

    # Case 2: letter_message in_review -> rejected/removed -> message rejected, thread stays open!
    tid2, mid2 = insert_thread_and_message(
        test_db_url,
        post_id=p2,
        initiator_id=sender["id"],
        author_id=author["id"],
        thread_status="active",
        msg_status="in_review",
    )
    cid2 = db_execute(
        test_db_url,
        "INSERT INTO moderation_cases (source, target_message_id, priority) VALUES ('ai_flag', %(mid)s, 2) RETURNING id",
        {"mid": mid2},
    )[0]["id"]
    r_rej = c_mod.post(
        f"/api/v1/moderation/cases/{cid2}/resolve",
        json={"resolution": "removed", "note": "Violates guidelines"},
        headers={"X-CSRF-Token": csrf_mod},
    )
    assert r_rej.status_code == 200
    assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_messages WHERE id = %(mid)s", {"mid": mid2})[0]["status"] == "rejected"
    assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(tid)s", {"tid": tid2})[0]["status"] == "active"

    # Case 3: Moderator blocked from ban/>7d suspension -> escalates -> Admin resolves with ban!
    tid3, mid3 = insert_thread_and_message(
        test_db_url,
        post_id=p3,
        initiator_id=sender["id"],
        author_id=author["id"],
        thread_status="active",
        msg_status="in_review",
    )
    cid3 = db_execute(
        test_db_url,
        "INSERT INTO moderation_cases (source, target_message_id, priority) VALUES ('ai_flag', %(mid)s, 3) RETURNING id",
        {"mid": mid3},
    )[0]["id"]
    assert (
        c_mod.post(
            f"/api/v1/moderation/cases/{cid3}/resolve",
            json={"resolution": "sanctioned", "note": "ban", "sanction": {"type": "ban", "reason": "severe"}},
            headers={"X-CSRF-Token": csrf_mod},
        ).status_code
        == 403
    )
    assert (
        c_mod.post(
            f"/api/v1/moderation/cases/{cid3}/escalate",
            json={"note": "Escalating for permanent ban"},
            headers={"X-CSRF-Token": csrf_mod},
        ).json()
        == {"status": "escalated"}
    )
    # Admin resolves escalated case with ban -> succeeds, sender banned!
    r_adm_ban = c_adm.post(
        f"/api/v1/moderation/cases/{cid3}/resolve",
        json={"resolution": "sanctioned", "note": "Confirmed severe", "sanction": {"type": "ban", "reason": "severe"}},
        headers={"X-CSRF-Token": csrf_adm},
    )
    assert r_adm_ban.status_code == 200
    assert db_execute(test_db_url, "SELECT status::text AS status FROM users WHERE id = %(uid)s", {"uid": sender["id"]})[0]["status"] == "banned"

    # Moderator CAN issue <= 7-day suspension on a post case.
    c_s2 = make_client()
    s2, _ = register_user(c_s2, email_sender, email="mod_susp_ok@example.com", nickname="mod_susp_ok", verify=True)
    p_s2 = insert_post_with_status(test_db_url, user_id=s2["id"], status="in_review", content="Spam")
    cid_s2 = db_execute(
        test_db_url,
        "INSERT INTO moderation_cases (source, target_post_id, priority) VALUES ('ai_flag', %(pid)s, 2) RETURNING id",
        {"pid": p_s2},
    )[0]["id"]
    r_mod_susp = c_mod.post(
        f"/api/v1/moderation/cases/{cid_s2}/resolve",
        json={
            "resolution": "sanctioned",
            "note": "3-day suspension",
            "sanction": {
                "type": "suspension",
                "reason": "spam",
                "ends_at": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
            },
        },
        headers={"X-CSRF-Token": csrf_mod},
    )
    assert r_mod_susp.status_code == 200
    assert db_execute(test_db_url, "SELECT status::text AS status FROM users WHERE id = %(uid)s", {"uid": s2["id"]})[0]["status"] == "suspended"


def test_moderation_and_admin_complete_endpoint_error_and_csrf_matrix(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    fake_id = str(uuid4())
    # All moderation & admin routes reject unauthenticated -> 401.
    for method, path, body in (
        ("GET", "/api/v1/moderation/cases", None),
        ("GET", f"/api/v1/moderation/cases/{fake_id}", None),
        ("POST", f"/api/v1/moderation/cases/{fake_id}/claim", None),
        ("POST", f"/api/v1/moderation/cases/{fake_id}/resolve", {"resolution": "dismissed", "note": "x"}),
        ("POST", f"/api/v1/moderation/cases/{fake_id}/escalate", {"note": "x"}),
        ("GET", "/api/v1/admin/users", None),
        ("GET", f"/api/v1/admin/users/{fake_id}", None),
        ("POST", f"/api/v1/admin/users/{fake_id}/suspend", {"reason": "x", "ends_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}),
        ("POST", f"/api/v1/admin/users/{fake_id}/unsuspend", {"reason": "x"}),
        ("POST", f"/api/v1/admin/users/{fake_id}/ban", {"reason": "x"}),
        ("PATCH", f"/api/v1/admin/users/{fake_id}/role", {"role": "moderator"}),
        ("GET", "/api/v1/admin/audit-logs", None),
    ):
        assert c_anon.request(method, path, json=body).status_code == 401

    c_mod = make_client()
    _, csrf_mod, _ = _promote_and_enable_mfa(
        c_mod, email_sender, test_db_url, email="mat_mod@example.com", nickname="mat_mod", role="moderator"
    )
    c_adm1 = make_client()
    adm1, csrf_adm1, _ = _promote_and_enable_mfa(
        c_adm1, email_sender, test_db_url, email="mat_adm1@example.com", nickname="mat_adm1", role="admin"
    )
    c_adm2 = make_client()
    _promote_and_enable_mfa(
        c_adm2, email_sender, test_db_url, email="mat_adm2@example.com", nickname="mat_adm2", role="admin"
    )

    # Missing CSRF -> 403 on all write endpoints.
    assert c_mod.post(f"/api/v1/moderation/cases/{fake_id}/claim").status_code == 403
    assert c_mod.post(f"/api/v1/moderation/cases/{fake_id}/resolve", json={"resolution": "dismissed", "note": "x"}).status_code == 403
    assert c_mod.post(f"/api/v1/moderation/cases/{fake_id}/escalate", json={"note": "x"}).status_code == 403
    assert c_adm1.post(f"/api/v1/admin/users/{fake_id}/suspend", json={"reason": "x", "ends_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}).status_code == 403
    assert c_adm1.post(f"/api/v1/admin/users/{fake_id}/unsuspend", json={"reason": "x"}).status_code == 403
    assert c_adm1.post(f"/api/v1/admin/users/{fake_id}/ban", json={"reason": "x"}).status_code == 403
    assert c_adm1.patch(f"/api/v1/admin/users/{fake_id}/role", json={"role": "member"}).status_code == 403

    # 404 NOT_FOUND on missing IDs for every moderation/admin action.
    assert c_mod.post(f"/api/v1/moderation/cases/{fake_id}/claim", headers={"X-CSRF-Token": csrf_mod}).status_code == 404
    assert c_mod.post(f"/api/v1/moderation/cases/{fake_id}/resolve", json={"resolution": "dismissed", "note": "x"}, headers={"X-CSRF-Token": csrf_mod}).status_code == 404
    assert c_mod.post(f"/api/v1/moderation/cases/{fake_id}/escalate", json={"note": "x"}, headers={"X-CSRF-Token": csrf_mod}).status_code == 404
    assert c_adm1.post(f"/api/v1/admin/users/{fake_id}/suspend", json={"reason": "x", "ends_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}, headers={"X-CSRF-Token": csrf_adm1}).status_code == 404
    assert c_adm1.post(f"/api/v1/admin/users/{fake_id}/unsuspend", json={"reason": "x"}, headers={"X-CSRF-Token": csrf_adm1}).status_code == 404
    assert c_adm1.post(f"/api/v1/admin/users/{fake_id}/ban", json={"reason": "x"}, headers={"X-CSRF-Token": csrf_adm1}).status_code == 404
    assert c_adm1.patch(f"/api/v1/admin/users/{fake_id}/role", json={"role": "member"}, headers={"X-CSRF-Token": csrf_adm1}).status_code == 404

    # Past ends_at on suspend -> 400 VALIDATION_ERROR; bad cursor on audit-logs -> 400 VALIDATION_ERROR.
    r_past = c_adm1.post(
        f"/api/v1/admin/users/{adm1['id']}/suspend",
        json={"reason": "past", "ends_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()},
        headers={"X-CSRF-Token": csrf_adm1},
    )
    assert r_past.status_code == 400
    assert r_past.json()["error"]["code"] == "VALIDATION_ERROR"
    assert c_adm1.get("/api/v1/admin/audit-logs?cursor=abc").status_code == 400

    # Admin self-role-change (with 2 active admins so LAST_ADMIN doesn't trigger) -> 403 FORBIDDEN.
    r_self = c_adm1.patch(
        f"/api/v1/admin/users/{adm1['id']}/role",
        json={"role": "member"},
        headers={"X-CSRF-Token": csrf_adm1},
    )
    assert r_self.status_code == 403
    assert r_self.json()["error"]["code"] == "FORBIDDEN"

    # Moderator cannot call any /admin/* endpoint -> 403 FORBIDDEN.
    assert c_mod.get("/api/v1/admin/audit-logs").json()["error"]["code"] == "FORBIDDEN"
    assert c_mod.post(f"/api/v1/admin/users/{fake_id}/ban", json={"reason": "x"}, headers={"X-CSRF-Token": csrf_mod}).json()["error"]["code"] == "FORBIDDEN"


