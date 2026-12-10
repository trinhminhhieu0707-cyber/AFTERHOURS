"""Tests for /api/v1/posts and /api/v1/posts/{id}/block-author (Rule 3, anonymity, IDOR, blocks)."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.errors import AppError
from app.core.policy import PolicyService
from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_post_with_status,
    insert_similar_impression,
    insert_thread_and_message,
    register_user,
)


def test_create_post_permissions_validation_and_mine_pagination(make_client, email_sender: CaptureEmailSender):
    c_anon = make_client()
    assert c_anon.post("/api/v1/posts", json={"type": "story", "content": "hi"}).status_code == 401

    c = make_client()
    _, csrf = register_user(c, email_sender, email="author@example.com", nickname="quiet_writer", verify=False)

    # Unverified email -> 403 EMAIL_NOT_VERIFIED.
    r_unver = c.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Unverified story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_unver.status_code == 403
    assert r_unver.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    # Verify email.
    tok = email_sender.latest_verification_token("author@example.com")
    assert c.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 204

    # Invalid topic_id -> 400 VALIDATION_ERROR.
    r_bad_topic = c.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Hello", "topic_id": 9999, "is_anonymous": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_bad_topic.status_code == 400
    assert r_bad_topic.json()["error"]["code"] == "VALIDATION_ERROR"

    # Whitespace-only content -> 400 VALIDATION_ERROR.
    r_blank = c.post(
        "/api/v1/posts",
        json={"type": "letter", "content": "   \n  ", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert r_blank.status_code == 400
    assert r_blank.json()["error"]["code"] == "VALIDATION_ERROR"

    # Valid creation (Phase 1 publishes directly).
    topics = c.get("/api/v1/topics").json()["items"]
    topic_id = topics[0]["id"]

    created_ids = []
    for i in range(3):
        r = c.post(
            "/api/v1/posts",
            json={
                "type": "story" if i % 2 == 0 else "letter",
                "content": f"Story number {i} written late at night.",
                "topic_id": topic_id,
                "is_anonymous": True,
            },
            headers={"X-CSRF-Token": csrf},
        )
        assert r.status_code == 201
        body = r.json()
        assert body["status"] == "published"
        assert body["published_at"] is not None
        assert body["topic"]["id"] == topic_id
        assert body["is_anonymous"] is True
        created_ids.append(body["id"])

    # Cursor pagination on GET /posts/mine.
    p1 = c.get("/api/v1/posts/mine?limit=2&status=published")
    assert p1.status_code == 200
    d1 = p1.json()
    assert len(d1["items"]) == 2
    assert d1["next_cursor"] is not None

    p2 = c.get(f"/api/v1/posts/mine?limit=2&status=published&cursor={d1['next_cursor']}")
    assert p2.status_code == 200
    d2 = p2.json()
    assert len(d2["items"]) == 1
    assert d2["next_cursor"] is None
    assert {i["id"] for i in d1["items"] + d2["items"]} == set(created_ids)

    # Invalid cursor -> 400 VALIDATION_ERROR.
    assert c.get("/api/v1/posts/mine?cursor=not-a-valid-cursor").status_code == 400


def test_post_read_rule3_anonymity_and_idor(make_client, email_sender: CaptureEmailSender, test_db_url: str):
    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="anon_a@example.com", nickname="secret_nick_a", verify=True)

    c_b = make_client()
    user_b, csrf_b = register_user(c_b, email_sender, email="anon_b@example.com", nickname="reader_b", verify=True)

    # A creates an anonymous published post and a non-anonymous published post.
    anon_post = c_a.post(
        "/api/v1/posts",
        json={"type": "story", "content": "My anonymous midnight confession", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    named_post = c_a.post(
        "/api/v1/posts",
        json={"type": "letter", "content": "Signed letter", "is_anonymous": False},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    b_source_post = c_b.post(
        "/api/v1/posts",
        json={"type": "story", "content": "B's own source story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_b},
    ).json()

    # Rule 3 / IDOR: B CANNOT read A's published post without similar_impressions or thread -> 404 NOT_FOUND.
    r_idor = c_b.get(f"/api/v1/posts/{anon_post['id']}")
    assert r_idor.status_code == 404
    assert r_idor.json()["error"]["code"] == "NOT_FOUND"

    # Expose anon_post and named_post to B via similar_impressions.
    insert_similar_impression(
        test_db_url,
        viewer_id=user_b["id"],
        source_post_id=b_source_post["id"],
        recommended_post_id=anon_post["id"],
        rank=1,
    )
    insert_similar_impression(
        test_db_url,
        viewer_id=user_b["id"],
        source_post_id=b_source_post["id"],
        recommended_post_id=named_post["id"],
        rank=2,
    )

    # Mandatory anonymity check (api_spec.md section 14):
    # Anonymous post MUST NOT contain user_id, email, or nickname anywhere in response.
    r_anon = c_b.get(f"/api/v1/posts/{anon_post['id']}")
    assert r_anon.status_code == 200
    anon_body = r_anon.json()
    assert anon_body["author"] is None
    assert anon_body["resonated_by_me"] is False
    assert "user_id" not in anon_body
    assert user_a["id"] not in r_anon.text
    assert "anon_a@example.com" not in r_anon.text
    assert "secret_nick_a" not in r_anon.text

    # Non-anonymous post shows author.nickname, still NEVER user_id or email.
    r_named = c_b.get(f"/api/v1/posts/{named_post['id']}")
    assert r_named.status_code == 200
    named_body = r_named.json()
    assert named_body["author"] == {"nickname": "secret_nick_a"}
    assert "user_id" not in named_body
    assert user_a["id"] not in r_named.text
    assert "anon_a@example.com" not in r_named.text

    # Unpublished statuses (pending, in_review, crisis, rejected, removed) -> 404 for B even with impression, 200 for owner A!
    for hidden_status in ("pending", "in_review", "crisis", "rejected", "removed"):
        pid = insert_post_with_status(test_db_url, user_id=user_a["id"], status=hidden_status, content=f"Status {hidden_status}")
        insert_similar_impression(
            test_db_url,
            viewer_id=user_b["id"],
            source_post_id=b_source_post["id"],
            recommended_post_id=pid,
            rank=3,
        )
        r_b_hidden = c_b.get(f"/api/v1/posts/{pid}")
        assert r_b_hidden.status_code == 404, f"Expected 404 for {hidden_status}, got {r_b_hidden.status_code}"
        assert r_b_hidden.json()["error"]["code"] == "NOT_FOUND"

        r_a_owner = c_a.get(f"/api/v1/posts/{pid}")
        assert r_a_owner.status_code == 200
        assert r_a_owner.json()["status"] == hidden_status
        if hidden_status == "crisis":
            assert r_a_owner.json()["support"]["items"] == []
            assert r_a_owner.json()["support"]["message"]

    # Rule 3 via thread membership (without similar_impressions).
    thread_post = c_a.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Visible through thread", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    assert c_b.get(f"/api/v1/posts/{thread_post['id']}").status_code == 404
    insert_thread_and_message(
        test_db_url,
        post_id=thread_post["id"],
        initiator_id=user_b["id"],
        author_id=user_a["id"],
        thread_status="active",
        msg_status="delivered",
    )
    assert c_b.get(f"/api/v1/posts/{thread_post['id']}").status_code == 200


def test_delete_post_idor_already_removed_and_thread_cleanup(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="del_a@example.com", nickname="del_a", verify=True)

    c_b = make_client()
    user_b, csrf_b = register_user(c_b, email_sender, email="del_b@example.com", nickname="del_b", verify=True)

    c_c = make_client()
    user_c, _ = register_user(c_c, email_sender, email="del_c@example.com", nickname="del_c", verify=True)

    post = c_a.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Post to remove", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()

    # Pending thread (from B) + active thread (from C).
    pending_tid, pending_mid = insert_thread_and_message(
        test_db_url,
        post_id=post["id"],
        initiator_id=user_b["id"],
        author_id=user_a["id"],
        thread_status="pending",
        msg_status="scheduled",
    )
    active_tid, active_mid = insert_thread_and_message(
        test_db_url,
        post_id=post["id"],
        initiator_id=user_c["id"],
        author_id=user_a["id"],
        thread_status="active",
        msg_status="scheduled",
    )

    # IDOR: B cannot delete A's post -> 404 NOT_FOUND.
    r_idor = c_b.delete(f"/api/v1/posts/{post['id']}", headers={"X-CSRF-Token": csrf_b})
    assert r_idor.status_code == 404
    assert r_idor.json()["error"]["code"] == "NOT_FOUND"

    # Owner deletes post -> 204.
    r_del = c_a.delete(f"/api/v1/posts/{post['id']}", headers={"X-CSRF-Token": csrf_a})
    assert r_del.status_code == 204

    # Deleting again -> 409 POST_ALREADY_REMOVED.
    r_dup = c_a.delete(f"/api/v1/posts/{post['id']}", headers={"X-CSRF-Token": csrf_a})
    assert r_dup.status_code == 409
    assert r_dup.json()["error"]["code"] == "POST_ALREADY_REMOVED"

    # Pending thread became declined and its scheduled message became cancelled; active thread stays active!
    t_rows = {
        r["id"]: r["status"]
        for r in db_execute(test_db_url, "SELECT id, status::text AS status FROM letter_threads")
    }
    m_rows = {
        r["id"]: r["status"]
        for r in db_execute(test_db_url, "SELECT id, status::text AS status FROM letter_messages")
    }
    assert t_rows[pending_tid] == "declined"
    assert m_rows[pending_mid] == "cancelled"
    assert t_rows[active_tid] == "active"
    assert m_rows[active_mid] == "scheduled"


def test_block_author_bidirectional_and_cancels_scheduled_letters(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="blk_a@example.com", nickname="blk_a", verify=True)

    c_b = make_client()
    user_b, csrf_b = register_user(c_b, email_sender, email="blk_b@example.com", nickname="blk_b", verify=True)

    post_a = c_a.post(
        "/api/v1/posts",
        json={"type": "story", "content": "A's story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    post_b = c_b.post(
        "/api/v1/posts",
        json={"type": "story", "content": "B's story", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_b},
    ).json()

    # Cannot block own post or unseen post -> 404 NOT_FOUND.
    assert c_a.post(f"/api/v1/posts/{post_a['id']}/block-author", headers={"X-CSRF-Token": csrf_a}).status_code == 404
    assert c_b.post(f"/api/v1/posts/{post_a['id']}/block-author", headers={"X-CSRF-Token": csrf_b}).status_code == 404
    assert c_b.post(f"/api/v1/posts/{uuid4()}/block-author", headers={"X-CSRF-Token": csrf_b}).status_code == 404

    # Expose mutual posts and create an active thread with a scheduled letter.
    insert_similar_impression(
        test_db_url, viewer_id=user_b["id"], source_post_id=post_b["id"], recommended_post_id=post_a["id"]
    )
    insert_similar_impression(
        test_db_url, viewer_id=user_a["id"], source_post_id=post_a["id"], recommended_post_id=post_b["id"]
    )
    tid, mid = insert_thread_and_message(
        test_db_url,
        post_id=post_a["id"],
        initiator_id=user_b["id"],
        author_id=user_a["id"],
        thread_status="active",
        msg_status="scheduled",
    )

    # B blocks A anonymously via A's post.
    r_blk = c_b.post(f"/api/v1/posts/{post_a['id']}/block-author", headers={"X-CSRF-Token": csrf_b})
    assert r_blk.status_code == 204
    assert r_blk.content == b""

    # Bidirectional disappearance: neither B nor A can view each other's post anymore -> 404 NOT_FOUND.
    assert c_b.get(f"/api/v1/posts/{post_a['id']}").status_code == 404
    assert c_a.get(f"/api/v1/posts/{post_b['id']}").status_code == 404

    # Active thread became blocked, scheduled letter became cancelled.
    t_status = db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(id)s", {"id": tid})[0]["status"]
    m_status = db_execute(test_db_url, "SELECT status::text AS status FROM letter_messages WHERE id = %(id)s", {"id": mid})[0]["status"]
    assert t_status == "blocked"
    assert m_status == "cancelled"

    # PolicyService enforces generic 403 ACTION_NOT_ALLOWED (never discloses block reason).
    import psycopg
    from psycopg.rows import dict_row

    policy = PolicyService()
    with psycopg.connect(test_db_url, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            with pytest.raises(AppError) as exc_info:
                policy.ensure_not_blocked(cur, user_a["id"], user_b["id"])
            assert exc_info.value.status_code == 403
            assert exc_info.value.code.value == "ACTION_NOT_ALLOWED"
            assert "block" not in exc_info.value.message.lower()


def test_safety_dev_stub_works_in_dev_and_refuses_to_boot_in_production(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    from fastapi.testclient import TestClient

    from app.main import create_app

    # 1. SAFETY_DEV_STUB=True when APP_ENV=production MUST refuse to start!
    with pytest.raises(RuntimeError, match="SAFETY_DEV_STUB"):
        create_app(
            make_settings(
                SAFETY_MODE="auto",
                SAFETY_DEV_STUB=True,
                app_env="production",
                MFA_ENCRYPTION_KEY="01" * 32,
            ),
            email_sender=email_sender,
        )

    # 2. Default SAFETY_DEV_STUB=False (without SAFETY_MODEL) -> NEVER auto-publishes;
    #    with inline worker it fail-safes to in_review, without inline worker stays 202 pending.
    prod_app = create_app(
        make_settings(
            SAFETY_MODE="auto",
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=False,
            SAFETY_SYNC_WAIT_SECONDS=0.0,
            app_env="production",
            COOKIE_SECURE=True,
            MFA_ENCRYPTION_KEY="01" * 32,
        ),
        email_sender=email_sender,
    )
    with TestClient(prod_app, base_url="https://testserver") as tc:
        _, csrf = register_user(tc, email_sender, email="prod_pend@example.com", nickname="prod_pend", verify=True)
        resp = tc.post(
            "/api/v1/posts",
            json={"type": "letter", "content": "Production post stays pending until worker", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 202
        assert resp.json()["status"] == "pending"
        assert resp.json()["published_at"] is None

    # 3. SAFETY_DEV_STUB=True in development -> runs full 3-layer Safety pipeline:
    #    safe text -> published + ai_results; phone number -> hard rule STILL upgrades to in_review!
    dev_app = create_app(
        make_settings(
            SAFETY_DEV_STUB=True,
            SAFETY_INLINE_WORKER=True,
            app_env="development",
        ),
        email_sender=email_sender,
    )
    with TestClient(dev_app) as tc:
        _, csrf = register_user(tc, email_sender, email="dev_stub@example.com", nickname="dev_stub", verify=True)
        r_safe = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Đêm nay trời mát mẻ và yên bình.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_safe.status_code == 201
        assert r_safe.json()["status"] == "published"

        r_phone = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Nhắn cho mình số 0912345678 nhé.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_phone.status_code == 201
        assert r_phone.json()["status"] == "in_review"
        assert len(db_execute(test_db_url, "SELECT id FROM ai_results WHERE model_name = 'dev-stub'")) == 2


def test_posts_mine_and_block_author_permission_boundaries(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_anon = make_client()
    assert c_anon.get("/api/v1/posts/mine").status_code == 401
    assert c_anon.get(f"/api/v1/posts/{uuid4()}").status_code == 401
    assert c_anon.delete(f"/api/v1/posts/{uuid4()}").status_code == 401
    assert c_anon.post(f"/api/v1/posts/{uuid4()}/block-author").status_code == 401

    c_unver = make_client()
    user_u, csrf_u = register_user(c_unver, email_sender, email="unv_blk@example.com", nickname="unv_blk", verify=False)
    r_blk = c_unver.post(f"/api/v1/posts/{uuid4()}/block-author", headers={"X-CSRF-Token": csrf_u})
    assert r_blk.status_code == 403
    assert r_blk.json()["error"]["code"] == "EMAIL_NOT_VERIFIED"

    # Suspended user gets 403 ACCOUNT_RESTRICTED on posts endpoints.
    db_execute(test_db_url, "UPDATE users SET status = 'suspended' WHERE id = %(id)s", {"id": user_u["id"]})
    assert c_unver.get("/api/v1/posts/mine").json()["error"]["code"] == "ACCOUNT_RESTRICTED"
    assert c_unver.get(f"/api/v1/posts/{uuid4()}").json()["error"]["code"] == "ACCOUNT_RESTRICTED"
    assert c_unver.delete(f"/api/v1/posts/{uuid4()}", headers={"X-CSRF-Token": csrf_u}).json()["error"]["code"] == "ACCOUNT_RESTRICTED"


