"""Phase 3 tests: /threads/* lifecycle, delayed delivery via ManualClock (no sleep), MESSAGE_IN_FLIGHT, block, expiry, anonymity."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.ai.similarity.embedding_providers import HashingProvider
from app.core.clock import ManualClock
from app.main import create_app
from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_post_with_status,
    insert_similar_impression,
    register_user,
)


class SafeLLMStub:
    def __init__(self, level: str = "none", categories: list[str] | None = None, support: bool = False) -> None:
        self.payload = json.dumps(
            {
                "risk_level": level,
                "categories": categories or [],
                "support_recommended": support,
                "confidence": "high",
                "reason": "stub",
            }
        )

    def complete(self, system: str, user: str) -> str:
        return self.payload


def _setup_two_users_and_exposed_post(app, email_sender: CaptureEmailSender, test_db_url: str, *, prefix: str):
    tc_author = TestClient(app)
    tc_author.__enter__()
    tc_init = TestClient(app)
    tc_init.__enter__()

    author, csrf_a = register_user(
        tc_author, email_sender, email=f"{prefix}_author@example.com", nickname=f"{prefix}_secret_author", verify=True
    )
    init_u, csrf_i = register_user(
        tc_init, email_sender, email=f"{prefix}_init@example.com", nickname=f"{prefix}_secret_init", verify=True
    )
    p_a = tc_author.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Một đêm rất yên tĩnh nhưng nhiều suy nghĩ.", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_a},
    ).json()
    p_i = tc_init.post(
        "/api/v1/posts",
        json={"type": "story", "content": "Bài nguồn của người đọc.", "is_anonymous": True},
        headers={"X-CSRF-Token": csrf_i},
    ).json()
    insert_similar_impression(
        test_db_url, viewer_id=init_u["id"], source_post_id=p_i["id"], recommended_post_id=p_a["id"]
    )
    return (tc_author, author, csrf_a, p_a), (tc_init, init_u, csrf_i, p_i)


def test_thread_delayed_delivery_visibility_accept_messages_in_flight_and_auto_close(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=True,
            THREAD_MAX_LETTERS=3,
            DELIVERY_DELAY_MIN_MINUTES=60,
            DELIVERY_DELAY_MAX_MINUTES=120,
        ),
        email_sender=email_sender,
        llm_client=SafeLLMStub("none"),
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    (tc_a, author, csrf_a, p_a), (tc_i, init_u, csrf_i, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="t1"
    )
    tc_other = TestClient(app)
    tc_other.__enter__()
    try:
        _, csrf_o = register_user(tc_other, email_sender, email="t1_other@example.com", nickname="t1_other", verify=True)

        # Cannot reply to own post -> 403 CANNOT_REPLY_OWN_POST.
        r_own = tc_a.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Replying to myself"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_own.status_code == 403
        assert r_own.json()["error"]["code"] == "CANNOT_REPLY_OWN_POST"

        # Unseen post (other user without impression) -> 404 NOT_FOUND.
        assert (
            tc_other.post(
                f"/api/v1/posts/{p_a['id']}/threads",
                json={"content": "Sneaky reply"},
                headers={"X-CSRF-Token": csrf_o},
            ).status_code
            == 404
        )

        # Initiator starts thread with Idempotency-Key -> letter #1 passes Safety -> scheduled, deliver_at in [60m, 120m].
        r_th = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Mình cũng từng cảm thấy giống bạn."},
            headers={"X-CSRF-Token": csrf_i, "Idempotency-Key": "th-idem-1"},
        )
        assert r_th.status_code == 201
        th_body = r_th.json()
        tid = th_body["thread"]["id"]
        m1_id = th_body["message"]["id"]
        assert th_body["thread"]["status"] == "pending"
        assert th_body["message"]["seq"] == 1
        assert th_body["message"]["status"] == "scheduled"
        deliver_at = datetime.fromisoformat(th_body["message"]["deliver_at"])
        delay_minutes = (deliver_at - clock.now()).total_seconds() / 60.0
        assert 60.0 <= delay_minutes <= 120.0

        # Idempotent retry returns identical payload without creating duplicate thread.
        r_th_dup_key = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Mình cũng từng cảm thấy giống bạn."},
            headers={"X-CSRF-Token": csrf_i, "Idempotency-Key": "th-idem-1"},
        )
        assert r_th_dup_key.status_code == 201
        assert r_th_dup_key.json() == th_body

        # Different key on same post -> 409 THREAD_EXISTS.
        r_exists = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Second attempt"},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r_exists.status_code == 409
        assert r_exists.json()["error"]["code"] == "THREAD_EXISTS"

        # MANDATORY TEST: Before deliver_at, worker delivers nothing; author does NOT see thread or letter #1!
        clock.advance(timedelta(minutes=59))
        assert app.state.worker.run_delivery_pass() == {"delivered": 0, "cancelled": 0}
        assert tc_a.get("/api/v1/threads").json()["items"] == []
        assert tc_a.get(f"/api/v1/threads/{tid}").status_code == 404
        r_early_acc = tc_a.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_a})
        assert r_early_acc.status_code == 409
        assert r_early_acc.json()["error"]["code"] == "FIRST_LETTER_NOT_DELIVERED"

        # Initiator sees own pending thread & scheduled letter #1, ZERO author identity leaked!
        i_det = tc_i.get(f"/api/v1/threads/{tid}")
        assert i_det.status_code == 200
        assert i_det.json()["counterparty_label"] == "Tác giả"
        assert "t1_secret_author" not in i_det.text
        assert author["id"] not in i_det.text
        assert "t1_author@example.com" not in i_det.text

        # Advance clock past 120m -> delivery worker delivers letter #1 idempotently!
        clock.advance(timedelta(minutes=62))
        assert app.state.worker.run_delivery_pass() == {"delivered": 1, "cancelled": 0}
        assert app.state.worker.run_delivery_pass() == {"delivered": 0, "cancelled": 0}

        # Author now sees thread (unread_count=1) and letter #1, ZERO initiator identity leaked!
        a_list = tc_a.get("/api/v1/threads").json()["items"]
        assert len(a_list) == 1
        assert a_list[0]["id"] == tid
        assert a_list[0]["role"] == "author"
        assert a_list[0]["counterparty_label"] == "Người viết thư"
        assert a_list[0]["unread_count"] == 1

        a_det = tc_a.get(f"/api/v1/threads/{tid}")
        assert a_det.status_code == 200
        assert len(a_det.json()["messages"]) == 1
        assert a_det.json()["messages"][0]["sender_label"] == "Người viết thư"
        assert "t1_secret_init" not in a_det.text
        assert init_u["id"] not in a_det.text
        assert "t1_init@example.com" not in a_det.text

        # IDOR: unrelated user gets 404 on thread detail/accept/messages/read/close/block.
        assert tc_other.get(f"/api/v1/threads/{tid}").status_code == 404
        assert tc_other.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_o}).status_code == 404
        assert tc_other.post(f"/api/v1/threads/{tid}/messages/{m1_id}/read", headers={"X-CSRF-Token": csrf_o}).status_code == 404

        # Author marks letter #1 read -> unread_count becomes 0; initiator marking own letter read -> 404.
        assert tc_i.post(f"/api/v1/threads/{tid}/messages/{m1_id}/read", headers={"X-CSRF-Token": csrf_i}).status_code == 404
        assert tc_a.post(f"/api/v1/threads/{tid}/messages/{m1_id}/read", headers={"X-CSRF-Token": csrf_a}).status_code == 204
        assert tc_a.get("/api/v1/threads").json()["items"][0]["unread_count"] == 0

        # Sending message while still pending -> 409 THREAD_NOT_OPEN.
        r_not_open = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Before accept"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_not_open.status_code == 409
        assert r_not_open.json()["error"]["code"] == "THREAD_NOT_OPEN"

        # Initiator cannot accept -> 403 FORBIDDEN; Author accepts -> 200 active; second accept -> 409 THREAD_NOT_PENDING.
        assert tc_i.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_i}).status_code == 403
        assert tc_a.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_a}).json() == {"status": "active"}
        assert tc_a.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_a}).json()["error"]["code"] == "THREAD_NOT_PENDING"

        # Author sends letter #2 (seq=2 assigned by server) with Idempotency-Key.
        r_m2 = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Cảm ơn bạn đã viết thư cho mình."},
            headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "msg-idem-2"},
        )
        assert r_m2.status_code == 201
        assert r_m2.json()["seq"] == 2
        assert r_m2.json()["status"] == "scheduled"
        # Retry same Idempotency-Key returns same response.
        assert (
            tc_a.post(
                f"/api/v1/threads/{tid}/messages",
                json={"content": "Cảm ơn bạn đã viết thư cho mình."},
                headers={"X-CSRF-Token": csrf_a, "Idempotency-Key": "msg-idem-2"},
            ).json()
            == r_m2.json()
        )

        # MANDATORY TEST: Second consecutive letter by same sender before prior delivered -> 409 MESSAGE_IN_FLIGHT!
        r_inflight = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Sending another right away"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_inflight.status_code == 409
        assert r_inflight.json()["error"]["code"] == "MESSAGE_IN_FLIGHT"

        # Before deliver_at, Initiator does NOT see letter #2.
        assert len(tc_i.get(f"/api/v1/threads/{tid}").json()["messages"]) == 1

        # Deliver letter #2.
        clock.advance(timedelta(minutes=121))
        assert app.state.worker.run_delivery_pass() == {"delivered": 1, "cancelled": 0}
        assert len(tc_i.get(f"/api/v1/threads/{tid}").json()["messages"]) == 2

        # Initiator sends final letter #3 (THREAD_MAX_LETTERS=3).
        r_m3 = tc_i.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Chúc bạn ngủ ngon, thư cuối nhé."},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r_m3.status_code == 201
        assert r_m3.json()["seq"] == 3

        # Attempting letter #4 while thread is still active (letter #3 in flight by initiator) -> author gets 409 THREAD_LIMIT_REACHED!
        r_lim = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Exceeding max_letters"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_lim.status_code == 409
        assert r_lim.json()["error"]["code"] == "THREAD_LIMIT_REACHED"

        # Delivering final letter #3 automatically closes the thread!
        clock.advance(timedelta(minutes=121))
        assert app.state.worker.run_delivery_pass() == {"delivered": 1, "cancelled": 0}
        assert tc_a.get(f"/api/v1/threads/{tid}").json()["status"] == "closed"
        assert (
            tc_a.post(
                f"/api/v1/threads/{tid}/messages",
                json={"content": "After auto-close"},
                headers={"X-CSRF-Token": csrf_a},
            ).json()["error"]["code"]
            == "THREAD_NOT_OPEN"
        )
    finally:
        tc_other.__exit__(None, None, None)
        tc_i.__exit__(None, None, None)
        tc_a.__exit__(None, None, None)


def test_mid_thread_block_cancels_scheduled_letter_and_returns_403_action_not_allowed(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(SAFETY_DEV_STUB=False, SAFETY_INLINE_WORKER=True),
        email_sender=email_sender,
        llm_client=SafeLLMStub("none"),
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    (tc_a, _, csrf_a, p_a), (tc_i, _, csrf_i, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="blk"
    )
    try:
        tid = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "First letter"},
            headers={"X-CSRF-Token": csrf_i},
        ).json()["thread"]["id"]
        clock.advance(timedelta(minutes=121))
        app.state.worker.run_delivery_pass()
        assert tc_a.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_a}).status_code == 200

        # Author queues letter #2 (scheduled).
        m2 = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "In-flight letter"},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        assert m2["status"] == "scheduled"

        # Initiator blocks via thread -> thread becomes blocked, scheduled letter becomes cancelled!
        r_blk = tc_i.post(f"/api/v1/threads/{tid}/block", headers={"X-CSRF-Token": csrf_i})
        assert r_blk.status_code == 204
        assert r_blk.content == b""

        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(id)s", {"id": tid})[0]["status"] == "blocked"
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_messages WHERE id = %(id)s", {"id": m2["id"]})[0]["status"] == "cancelled"

        # Advancing clock delivers nothing.
        clock.advance(timedelta(minutes=121))
        assert app.state.worker.run_delivery_pass() == {"delivered": 0, "cancelled": 0}

        # MANDATORY TEST: Sending next message after block -> 403 ACTION_NOT_ALLOWED (no block reason disclosed).
        r_send = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Trying to send after block"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_send.status_code == 403
        assert r_send.json()["error"]["code"] == "ACTION_NOT_ALLOWED"
        assert "block" not in r_send.json()["error"]["message"].lower()
    finally:
        tc_i.__exit__(None, None, None)
        tc_a.__exit__(None, None, None)


def test_thread_decline_close_expiry_and_delivery_recheck_on_suspended_sender(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=True,
            RATE_LIMIT_ENABLED=False,
            THREAD_PENDING_TTL_DAYS=7,
            THREAD_IDLE_TTL_DAYS=30,
        ),
        email_sender=email_sender,
        llm_client=SafeLLMStub("none"),
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )

    # 1. Pending thread expires after 7 days -> declined & cancels any in-flight letter.
    (tc_a1, _, csrf_a1, p_a1), (tc_i1, _, csrf_i1, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="exp1"
    )
    # 2. Active thread expires after 30 idle days -> closed.
    (tc_a2, _, csrf_a2, p_a2), (tc_i2, _, csrf_i2, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="exp2"
    )
    # 3. Decline & close explicit endpoints + suspended sender cancelled on delivery.
    (tc_a3, _, csrf_a3, p_a3), (tc_i3, init_u3, csrf_i3, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="exp3"
    )
    try:
        tid_pend = tc_i1.post(
            f"/api/v1/posts/{p_a1['id']}/threads",
            json={"content": "Unanswered letter"},
            headers={"X-CSRF-Token": csrf_i1},
        ).json()["thread"]["id"]

        tid_act = tc_i2.post(
            f"/api/v1/posts/{p_a2['id']}/threads",
            json={"content": "Accepted then idle"},
            headers={"X-CSRF-Token": csrf_i2},
        ).json()["thread"]["id"]

        # Suspended sender's scheduled letter MUST be cancelled by delivery worker (never delivered).
        r_t3 = tc_i3.post(
            f"/api/v1/posts/{p_a3['id']}/threads",
            json={"content": "Sender gets suspended before delivery"},
            headers={"X-CSRF-Token": csrf_i3},
        ).json()
        db_execute(test_db_url, "UPDATE users SET status = 'suspended' WHERE id = %(uid)s", {"uid": init_u3["id"]})

        clock.advance(timedelta(minutes=121))
        deliv = app.state.worker.run_delivery_pass()
        assert deliv == {"delivered": 2, "cancelled": 1}
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_messages WHERE id = %(id)s", {"id": r_t3["message"]["id"]})[0]["status"] == "cancelled"

        # Accept tid_act so it becomes active (30-day idle TTL).
        assert tc_a2.post(f"/api/v1/threads/{tid_act}/accept", headers={"X-CSRF-Token": csrf_a2}).status_code == 200

        # Advance 6 days: nothing expired yet.
        clock.advance(timedelta(days=6))
        assert app.state.worker.run_expiry_pass() == {"declined": 0, "closed": 0}

        # Advance 2 more days (total > 7d): both pending threads (tid_pend & r_t3) become declined; tid_act stays active!
        clock.advance(timedelta(days=2))
        assert app.state.worker.run_expiry_pass() == {"declined": 2, "closed": 0}
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(id)s", {"id": tid_pend})[0]["status"] == "declined"
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(id)s", {"id": tid_act})[0]["status"] == "active"

        # Advance 25 more days (total > 30d idle): tid_act becomes closed!
        clock.advance(timedelta(days=25))
        assert app.state.worker.run_expiry_pass() == {"declined": 0, "closed": 1}
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_threads WHERE id = %(id)s", {"id": tid_act})[0]["status"] == "closed"

        # Explicit decline & close endpoints.
        (tc_a4, _, csrf_a4, p_a4), (tc_i4, _, csrf_i4, _) = _setup_two_users_and_exposed_post(
            app, email_sender, test_db_url, prefix="dec"
        )
        try:
            tid_dec = tc_i4.post(
                f"/api/v1/posts/{p_a4['id']}/threads",
                json={"content": "Will be declined"},
                headers={"X-CSRF-Token": csrf_i4},
            ).json()["thread"]["id"]
            clock.advance(timedelta(minutes=121))
            app.state.worker.run_delivery_pass()
            assert tc_a4.post(f"/api/v1/threads/{tid_dec}/decline", headers={"X-CSRF-Token": csrf_a4}).json() == {"status": "declined"}
            assert tc_a4.post(f"/api/v1/threads/{tid_dec}/decline", headers={"X-CSRF-Token": csrf_a4}).json()["error"]["code"] == "THREAD_NOT_PENDING"
            assert tc_a4.post(f"/api/v1/threads/{tid_dec}/close", headers={"X-CSRF-Token": csrf_a4}).json()["error"]["code"] == "THREAD_NOT_OPEN"
        finally:
            tc_i4.__exit__(None, None, None)
            tc_a4.__exit__(None, None, None)
    finally:
        for tc in (tc_i3, tc_a3, tc_i2, tc_a2, tc_i1, tc_a1):
            tc.__exit__(None, None, None)


def test_crisis_letter_rejected_with_support_and_never_delivered(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(SAFETY_DEV_STUB=False, SAFETY_INLINE_WORKER=True),
        email_sender=email_sender,
        llm_client=SafeLLMStub("crisis", categories=["self_harm_imminent"], support=True),
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    tc_a = TestClient(app)
    tc_a.__enter__()
    tc_i = TestClient(app)
    tc_i.__enter__()
    try:
        author, _ = register_user(tc_a, email_sender, email="cri_author@example.com", nickname="cri_author", verify=True)
        init_u, csrf_i = register_user(tc_i, email_sender, email="cri_init@example.com", nickname="cri_init", verify=True)
        p_a_id = insert_post_with_status(test_db_url, user_id=author["id"], status="published", content="Safe story")
        p_i_id = insert_post_with_status(test_db_url, user_id=init_u["id"], status="published", content="Reader story")
        insert_similar_impression(
            test_db_url, viewer_id=init_u["id"], source_post_id=p_i_id, recommended_post_id=p_a_id
        )

        r = tc_i.post(
            f"/api/v1/posts/{p_a_id}/threads",
            json={"content": "Lời từ biệt cuối cùng."},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r.status_code == 201
        body = r.json()
        assert body["message"]["status"] == "rejected"
        assert body["message"]["support"]["items"] == []
        assert isinstance(body["message"]["support"]["message"], str) and body["message"]["support"]["message"]

        # Even after advancing clock, rejected letter is NEVER delivered and author never sees thread!
        clock.advance(timedelta(hours=5))
        assert app.state.worker.run_delivery_pass() == {"delivered": 0, "cancelled": 0}
        assert tc_a.get("/api/v1/threads").json()["items"] == []
    finally:
        tc_i.__exit__(None, None, None)
        tc_a.__exit__(None, None, None)


def test_threads_permissions_csrf_close_cancel_and_rate_limits(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(SAFETY_DEV_STUB=False, SAFETY_INLINE_WORKER=True),
        email_sender=email_sender,
        llm_client=SafeLLMStub("none"),
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    fake_id = str(uuid4())
    tc_anon = TestClient(app)
    tc_anon.__enter__()
    tc_unv = TestClient(app)
    tc_unv.__enter__()
    (tc_a, author, csrf_a, p_a), (tc_i, init_u, csrf_i, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="clz"
    )
    try:
        # Unauthenticated -> 401 on every threads route.
        for method, path, body in (
            ("POST", f"/api/v1/posts/{fake_id}/threads", {"content": "hi"}),
            ("GET", "/api/v1/threads", None),
            ("GET", f"/api/v1/threads/{fake_id}", None),
            ("POST", f"/api/v1/threads/{fake_id}/accept", None),
            ("POST", f"/api/v1/threads/{fake_id}/decline", None),
            ("POST", f"/api/v1/threads/{fake_id}/messages", {"content": "hi"}),
            ("POST", f"/api/v1/threads/{fake_id}/messages/{fake_id}/read", None),
            ("POST", f"/api/v1/threads/{fake_id}/close", None),
            ("POST", f"/api/v1/threads/{fake_id}/block", None),
        ):
            assert tc_anon.request(method, path, json=body).status_code == 401

        _, csrf_u = register_user(tc_unv, email_sender, email="th_unv@example.com", nickname="th_unv", verify=False)
        assert tc_unv.post(f"/api/v1/posts/{fake_id}/threads", json={"content": "hi"}, headers={"X-CSRF-Token": csrf_u}).json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
        assert tc_unv.post(f"/api/v1/threads/{fake_id}/messages", json={"content": "hi"}, headers={"X-CSRF-Token": csrf_u}).json()["error"]["code"] == "EMAIL_NOT_VERIFIED"
        # Missing CSRF -> 403.
        assert tc_unv.post(f"/api/v1/threads/{fake_id}/close").status_code == 403
        assert tc_unv.post(f"/api/v1/threads/{fake_id}/block").status_code == 403

        tid = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Hello"},
            headers={"X-CSRF-Token": csrf_i},
        ).json()["thread"]["id"]
        clock.advance(timedelta(minutes=121))
        app.state.worker.run_delivery_pass()
        assert tc_a.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_a}).status_code == 200

        # Queue letter #2, then close thread -> closes thread & cancels scheduled letter!
        m2 = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "In flight before close"},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        assert tc_i.post(f"/api/v1/threads/{tid}/close", headers={"X-CSRF-Token": csrf_i}).json() == {"status": "closed"}
        assert db_execute(test_db_url, "SELECT status::text AS status FROM letter_messages WHERE id = %(id)s", {"id": m2["id"]})[0]["status"] == "cancelled"

        # Rate limits: thread_create 5/day, message_create 20/day -> 429 RATE_LIMITED + Retry-After.
        day_window = datetime.fromtimestamp(
            (int(datetime.now(timezone.utc).timestamp()) // 86400) * 86400, tz=timezone.utc
        )
        db_execute(
            test_db_url,
            "INSERT INTO rate_limits (bucket, window_start, count) VALUES (%(b)s, %(w)s, 5) ON CONFLICT (bucket, window_start) DO UPDATE SET count = 5",
            {"b": f"thread_create:{init_u['id']}", "w": day_window},
        )
        r_rl_th = tc_i.post(f"/api/v1/posts/{p_a['id']}/threads", json={"content": "Over limit"}, headers={"X-CSRF-Token": csrf_i})
        assert r_rl_th.status_code == 429
        assert int(r_rl_th.headers["Retry-After"]) >= 1

        db_execute(
            test_db_url,
            "INSERT INTO rate_limits (bucket, window_start, count) VALUES (%(b)s, %(w)s, 20) ON CONFLICT (bucket, window_start) DO UPDATE SET count = 20",
            {"b": f"message_create:{author['id']}", "w": day_window},
        )
        r_rl_msg = tc_a.post(f"/api/v1/threads/{tid}/messages", json={"content": "Over limit"}, headers={"X-CSRF-Token": csrf_a})
        assert r_rl_msg.status_code == 429
        assert int(r_rl_msg.headers["Retry-After"]) >= 1
    finally:
        for tc in (tc_i, tc_a, tc_unv, tc_anon):
            tc.__exit__(None, None, None)


def test_concurrent_two_workers_deliver_due_letter_exactly_once(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    """Two concurrent workers racing on the same due letter must deliver it EXACTLY ONCE."""
    import threading

    from app.worker import JobWorker

    clock = ManualClock(datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(SAFETY_DEV_STUB=False, SAFETY_INLINE_WORKER=True),
        email_sender=email_sender,
        llm_client=SafeLLMStub("none"),
        embedding_provider=HashingProvider(dim=1024),
        clock=clock,
    )
    (tc_a, _, _, p_a), (tc_i, _, csrf_i, _) = _setup_two_users_and_exposed_post(
        app, email_sender, test_db_url, prefix="conc"
    )
    try:
        r_th = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Concurrent delivery target letter"},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r_th.status_code == 201
        mid = r_th.json()["message"]["id"]

        clock.advance(timedelta(minutes=121))

        w1 = JobWorker(app.state.db, app.state.safety_service, clock=clock, worker_id="worker-1")
        w2 = JobWorker(app.state.db, app.state.safety_service, clock=clock, worker_id="worker-2")
        barrier = threading.Barrier(2)
        results: list[dict[str, int]] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def _run(worker: JobWorker) -> None:
            try:
                barrier.wait(timeout=5.0)
                res = worker.run_delivery_pass()
                with lock:
                    results.append(res)
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(exc)

        t1 = threading.Thread(target=_run, args=(w1,))
        t2 = threading.Thread(target=_run, args=(w2,))
        t1.start()
        t2.start()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)

        assert errors == []
        assert len(results) == 2
        assert sum(r["delivered"] for r in results) == 1
        assert sum(r["cancelled"] for r in results) == 0

        row = db_execute(
            test_db_url,
            "SELECT status::text AS status, delivered_at FROM letter_messages WHERE id = %(id)s",
            {"id": mid},
        )[0]
        assert row["status"] == "delivered"
        assert row["delivered_at"] is not None
    finally:
        tc_i.__exit__(None, None, None)
        tc_a.__exit__(None, None, None)

