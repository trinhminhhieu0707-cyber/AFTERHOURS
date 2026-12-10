"""Tests for /api/v1/reports endpoints (visibility enforcement, moderation_case creation, IDOR)."""
from __future__ import annotations

from uuid import uuid4

from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_similar_impression,
    insert_thread_and_message,
    register_user,
)


def test_report_post_and_message_visibility_and_moderation_case(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    assert (
        c_anon.post(
            "/api/v1/reports",
            json={"target_type": "post", "target_id": str(uuid4()), "reason": "spam"},
        ).status_code
        == 401
    )

    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="rep_a@example.com", nickname="rep_a", verify=True)

    c_b = make_client()
    user_b, csrf_b = register_user(c_b, email_sender, email="rep_b@example.com", nickname="rep_b", verify=True)

    post_a = c_a.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Reported story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    post_b = c_b.post(
        "/api/v1/posts",
        json={"type": "story", "content": "B's story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_b},
    ).json()

    # IDOR / visibility: B cannot report A's unseen post, own post, or a user_id -> 404 NOT_FOUND.
    for target_type, target_id in (
        ("post", post_a["id"]),
        ("post", post_b["id"]),
        ("user", user_a["id"]),
    ):
        r = c_b.post(
            "/api/v1/reports",
            json={"target_type": target_type, "target_id": target_id, "reason": "spam"},
            headers={"X-CSRF-Token": csrf_b},
        )
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "NOT_FOUND"

    # Expose post_a to B via similar_impressions -> B CAN now report it.
    insert_similar_impression(
        test_db_url, viewer_id=user_b["id"], source_post_id=post_b["id"], recommended_post_id=post_a["id"]
    )
    r_ok = c_b.post(
        "/api/v1/reports",
        json={
            "target_type": "post",
            "target_id": post_a["id"],
            "reason": "self_harm",
            "detail": "Concerning statement.",
        },
        headers={"X-CSRF-Token": csrf_b},
    )
    assert r_ok.status_code == 201
    report_id = r_ok.json()["id"]

    # Moderation case was automatically created in the same transaction with priority 3 for self_harm.
    cases = db_execute(
        test_db_url,
        "SELECT source::text AS source, report_id, target_post_id, priority, status::text AS status FROM moderation_cases",
    )
    assert len(cases) == 1
    assert cases[0]["source"] == "user_report"
    assert str(cases[0]["report_id"]) == report_id
    assert str(cases[0]["target_post_id"]) == post_a["id"]
    assert cases[0]["priority"] == 3
    assert cases[0]["status"] == "open"

    # Duplicate report on same post by same reporter returns 200 {id} (first was 201), no duplicate case.
    r_dup = c_b.post(
        "/api/v1/reports",
        json={"target_type": "post", "target_id": post_a["id"], "reason": "self_harm"},
        headers={"X-CSRF-Token": csrf_b},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["id"] == report_id
    assert len(db_execute(test_db_url, "SELECT id FROM moderation_cases")) == 1

    # Message reporting: undelivered message -> 404; delivered received message -> 201!
    tid, scheduled_mid = insert_thread_and_message(
        test_db_url,
        post_id=post_b["id"],
        initiator_id=user_a["id"],
        author_id=user_b["id"],
        thread_status="active",
        sender_id=user_a["id"],
        msg_status="scheduled",
        seq=1,
    )
    r_unseen_msg = c_b.post(
        "/api/v1/reports",
        json={"target_type": "message", "target_id": str(scheduled_mid), "reason": "harassment"},
        headers={"X-CSRF-Token": csrf_b},
    )
    assert r_unseen_msg.status_code == 404

    db_execute(
        test_db_url,
        "UPDATE letter_messages SET status = 'delivered', delivered_at = now() WHERE id = %(id)s",
        {"id": scheduled_mid},
    )
    r_seen_msg = c_b.post(
        "/api/v1/reports",
        json={"target_type": "message", "target_id": str(scheduled_mid), "reason": "harassment"},
        headers={"X-CSRF-Token": csrf_b},
    )
    assert r_seen_msg.status_code == 201

    # GET /reports/mine returns only caller's reports.
    mine_b = c_b.get("/api/v1/reports/mine")
    assert mine_b.status_code == 200
    assert len(mine_b.json()["items"]) == 2
    assert mine_b.json()["items"][0]["status"] == "open"

    mine_a = c_a.get("/api/v1/reports/mine")
    assert mine_a.status_code == 200
    assert mine_a.json()["items"] == []


def test_reports_mine_permissions_and_pagination(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    assert c_anon.get("/api/v1/reports/mine").status_code == 401

    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="rm_a@example.com", nickname="rm_a", verify=True)
    c_b = make_client()
    user_b, csrf_b = register_user(c_b, email_sender, email="rm_b@example.com", nickname="rm_b", verify=True)

    p_b = c_b.post(
        "/api/v1/posts",
        json={"type": "story", "content": "B source", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_b},
    ).json()

    created_report_ids = []
    for i in range(3):
        p_a = c_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": f"A story {i}", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        insert_similar_impression(
            test_db_url, viewer_id=user_b["id"], source_post_id=p_b["id"], recommended_post_id=p_a["id"], rank=i + 1
        )
        r = c_b.post(
            "/api/v1/reports",
            json={"target_type": "post", "target_id": p_a["id"], "reason": "spam"},
            headers={"X-CSRF-Token": csrf_b},
        )
        assert r.status_code == 201
        created_report_ids.append(r.json()["id"])

    page1 = c_b.get("/api/v1/reports/mine?limit=2").json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"] is not None
    page2 = c_b.get(f"/api/v1/reports/mine?limit=2&cursor={page1['next_cursor']}").json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None
    assert {i["id"] for i in page1["items"] + page2["items"]} == set(created_report_ids)

    # Suspended user gets 403 ACCOUNT_RESTRICTED.
    db_execute(test_db_url, "UPDATE users SET status = 'suspended' WHERE id = %(id)s", {"id": user_b["id"]})
    assert c_b.get("/api/v1/reports/mine").json()["error"]["code"] == "ACCOUNT_RESTRICTED"
    assert (
        c_b.post(
            "/api/v1/reports",
            json={"target_type": "post", "target_id": str(uuid4()), "reason": "spam"},
            headers={"X-CSRF-Token": csrf_b},
        ).json()["error"]["code"]
        == "ACCOUNT_RESTRICTED"
    )


