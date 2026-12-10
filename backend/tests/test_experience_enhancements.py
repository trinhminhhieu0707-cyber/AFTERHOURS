"""Tests for 005 Experience Enhancements: Nightly Prompt, 3 Resonance Moods,
Faster Active Replies & Mutual +6 Thread Extension, Daily Bottle, and Time Capsules.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient

from app.core.clock import ManualClock
from app.main import create_app
from tests.conftest import CaptureEmailSender, db_execute, insert_similar_impression, register_user


def test_nightly_prompt_and_three_resonance_moods(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    # 2026-10-10 22:00 VN (15:00 UTC) and 2026-10-11 02:30 VN (19:30 UTC) share the SAME night cycle!
    clock = ManualClock(datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc))
    app = create_app(make_settings(SAFETY_DEV_STUB=True), email_sender=email_sender, clock=clock)

    with TestClient(app) as tc_a, TestClient(app) as tc_b, TestClient(app) as tc_c:
        user_a, csrf_a = register_user(tc_a, email_sender, email="np_a@example.com", nickname="np_author", verify=True)
        user_b, csrf_b = register_user(tc_b, email_sender, email="np_b@example.com", nickname="np_reader1", verify=True)
        user_c, csrf_c = register_user(tc_c, email_sender, email="np_c@example.com", nickname="np_reader2", verify=True)

        p1 = tc_a.get("/api/v1/prompts/tonight")
        assert p1.status_code == 200
        prompt_data = p1.json()
        assert prompt_data["night_date"] == "2026-10-10"
        assert prompt_data["prompt_key"]
        assert len(prompt_data["question"]) > 15

        # At 02:30 AM local (still before 05:00 AM rollover), tonight's prompt stays identical.
        clock.advance(timedelta(hours=4, minutes=30))
        assert tc_a.get("/api/v1/prompts/tonight").json()["prompt_key"] == prompt_data["prompt_key"]

        # Invalid prompt_key -> 400 VALIDATION_ERROR.
        r_bad = tc_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Test", "is_anonymous": True, "prompt_key": "nonexistent_key"},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_bad.status_code == 400
        assert r_bad.json()["error"]["code"] == "VALIDATION_ERROR"

        # Valid post answering tonight's prompt.
        r_post = tc_a.post(
            "/api/v1/posts",
            json={
                "type": "story",
                "content": "Trả lời câu hỏi đêm nay thật chậm rãi.",
                "topic_id": prompt_data["suggested_topic_id"],
                "is_anonymous": True,
                "prompt_key": prompt_data["prompt_key"],
            },
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_post.status_code == 201
        post_id = r_post.json()["id"]
        assert r_post.json()["prompt_question"] == prompt_data["question"]

        # Expose post to B and C via similar_impressions.
        src_b = tc_b.post(
            "/api/v1/posts",
            json={"type": "story", "content": "B source", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_b},
        ).json()["id"]
        src_c = tc_c.post(
            "/api/v1/posts",
            json={"type": "story", "content": "C source", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_c},
        ).json()["id"]
        insert_similar_impression(test_db_url, viewer_id=user_b["id"], source_post_id=src_b, recommended_post_id=post_id)
        insert_similar_impression(test_db_url, viewer_id=user_c["id"], source_post_id=src_c, recommended_post_id=post_id)

        # B sends 'warm_hug', then switches to 'thank_you'; C sends 'warm_hug'.
        r_hug = tc_b.post(
            f"/api/v1/posts/{post_id}/resonance",
            json={"kind": "warm_hug"},
            headers={"X-CSRF-Token": csrf_b},
        )
        assert r_hug.status_code == 201
        assert r_hug.json()["kind"] == "warm_hug"

        b_view = tc_b.get(f"/api/v1/posts/{post_id}").json()
        assert b_view["resonated_by_me"] is True
        assert b_view["my_resonance_kind"] == "warm_hug"
        assert b_view["prompt_question"] == prompt_data["question"]
        assert b_view["author"] is None

        # Switch B's mood via DELETE + POST -> 'thank_you'.
        assert tc_b.delete(f"/api/v1/posts/{post_id}/resonance", headers={"X-CSRF-Token": csrf_b}).status_code == 204
        assert (
            tc_b.post(
                f"/api/v1/posts/{post_id}/resonance",
                json={"kind": "thank_you"},
                headers={"X-CSRF-Token": csrf_b},
            ).status_code
            == 201
        )
        assert (
            tc_c.post(
                f"/api/v1/posts/{post_id}/resonance",
                json={"kind": "warm_hug"},
                headers={"X-CSRF-Token": csrf_c},
            ).status_code
            == 201
        )

        # Owner sees qualitative distinct moods received (NO numeric count!).
        owner_view = tc_a.get(f"/api/v1/posts/{post_id}").json()
        assert sorted(owner_view["resonance_moods_received"]) == ["thank_you", "warm_hug"]


def test_faster_active_reply_delay_and_mutual_plus6_thread_extension(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 11, 1, 20, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=True,
            DELIVERY_DELAY_MIN_MINUTES=60,
            DELIVERY_DELAY_MAX_MINUTES=120,
            ACTIVE_DELIVERY_DELAY_MIN_MINUTES=5,
            ACTIVE_DELIVERY_DELAY_MAX_MINUTES=15,
            THREAD_MAX_LETTERS=2,
            THREAD_EXTEND_STEP=6,
            THREAD_EXTEND_MAX_CAP=14,
        ),
        email_sender=email_sender,
        clock=clock,
    )

    with TestClient(app) as tc_a, TestClient(app) as tc_i, TestClient(app) as tc_stranger:
        author, csrf_a = register_user(tc_a, email_sender, email="ext_a@example.com", nickname="ext_a", verify=True)
        init_u, csrf_i = register_user(tc_i, email_sender, email="ext_i@example.com", nickname="ext_i", verify=True)
        _, csrf_s = register_user(tc_stranger, email_sender, email="ext_s@example.com", nickname="ext_s", verify=True)

        p_a = tc_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Bài viết gốc để thử nhịp thư linh hoạt.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        p_i = tc_i.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Bài nguồn của người viết thư.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_i},
        ).json()
        insert_similar_impression(test_db_url, viewer_id=init_u["id"], source_post_id=p_i["id"], recommended_post_id=p_a["id"])

        # Letter #1 uses initial slow delay [60m, 120m].
        r_t = tc_i.post(
            f"/api/v1/posts/{p_a['id']}/threads",
            json={"content": "Lá thư làm quen đầu tiên."},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r_t.status_code == 201
        tid = r_t.json()["thread"]["id"]
        d1 = (datetime.fromisoformat(r_t.json()["message"]["deliver_at"]) - clock.now()).total_seconds() / 60.0
        assert 60.0 <= d1 <= 120.0

        # Deliver letter #1 and author accepts.
        clock.advance(timedelta(minutes=121))
        app.state.worker.run_delivery_pass()
        assert tc_a.post(f"/api/v1/threads/{tid}/accept", headers={"X-CSRF-Token": csrf_a}).status_code == 200

        # Letter #2 (active thread!) uses fast reply delay [5m, 15m]!
        r_m2 = tc_a.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Hồi đáp nhanh hơn sau khi đã kết nối."},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_m2.status_code == 201
        d2 = (datetime.fromisoformat(r_m2.json()["deliver_at"]) - clock.now()).total_seconds() / 60.0
        assert 5.0 <= d2 <= 15.0

        # Deliver letter #2 -> reaches max_letters=2 -> naturally auto-closes!
        clock.advance(timedelta(minutes=16))
        app.state.worker.run_delivery_pass()
        det_closed = tc_a.get(f"/api/v1/threads/{tid}").json()
        assert det_closed["status"] == "closed"
        assert det_closed["naturally_completed"] is True
        assert det_closed["can_request_extend"] is True

        # IDOR: stranger gets 404 on extend.
        assert tc_stranger.post(f"/api/v1/threads/{tid}/extend", headers={"X-CSRF-Token": csrf_s}).status_code == 404

        # Step 1: Author requests +6 extension -> not extended yet (needs mutual consent!).
        r_ext1 = tc_a.post(f"/api/v1/threads/{tid}/extend", headers={"X-CSRF-Token": csrf_a})
        assert r_ext1.status_code == 200
        assert r_ext1.json()["extended"] is False
        assert r_ext1.json()["max_letters"] == 2

        det_for_init = tc_i.get(f"/api/v1/threads/{tid}").json()
        assert det_for_init["extend_requested_by_counterparty"] is True
        assert det_for_init["extend_requested_by_me"] is False

        # Step 2: Initiator ALSO agrees -> thread reopens ('active') and max_letters becomes 2 + 6 = 8!
        r_ext2 = tc_i.post(f"/api/v1/threads/{tid}/extend", headers={"X-CSRF-Token": csrf_i})
        assert r_ext2.status_code == 200
        assert r_ext2.json()["extended"] is True
        assert r_ext2.json()["status"] == "active"
        assert r_ext2.json()["max_letters"] == 8

        # Initiator can now immediately send letter #3!
        r_m3 = tc_i.post(
            f"/api/v1/threads/{tid}/messages",
            json={"content": "Lá thư thứ 3 trong chặng mới!"},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r_m3.status_code == 201
        assert r_m3.json()["seq"] == 3

        # Manually closing the thread prevents any extension (`naturally_completed=False` -> 409 THREAD_NOT_OPEN).
        assert tc_a.post(f"/api/v1/threads/{tid}/close", headers={"X-CSRF-Token": csrf_a}).status_code == 200
        r_manual_ext = tc_i.post(f"/api/v1/threads/{tid}/extend", headers={"X-CSRF-Token": csrf_i})
        assert r_manual_ext.status_code == 409
        assert r_manual_ext.json()["error"]["code"] == "THREAD_NOT_OPEN"


def test_daily_bottle_one_per_day_grants_rule3_and_time_capsule_seal_unlock(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 11, 5, 16, 0, tzinfo=timezone.utc))
    app = create_app(make_settings(SAFETY_DEV_STUB=True), email_sender=email_sender, clock=clock)

    with TestClient(app) as tc_writer, TestClient(app) as tc_finder:
        _, csrf_w = register_user(tc_writer, email_sender, email="bot_w@example.com", nickname="bot_w", verify=True)
        _, csrf_f = register_user(tc_finder, email_sender, email="bot_f@example.com", nickname="bot_f", verify=True)

        # Writer publishes 2 anonymous stories (finder has written 0 posts!).
        w_p1 = tc_writer.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Chai thư trôi trong đêm mưa số 1.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_w},
        ).json()["id"]
        w_p2 = tc_writer.post(
            "/api/v1/posts",
            json={"type": "letter", "content": "Chai thư trôi trong đêm mưa số 2.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_w},
        ).json()["id"]

        # Before picking bottle, finder gets 404 on writer's posts (Rule 3 enforced).
        assert tc_finder.get(f"/api/v1/posts/{w_p1}").status_code == 404
        assert tc_finder.get("/api/v1/bottles/today").json()["picked_today"] is False

        # Pick tonight's bottle -> gets 1 of writer's stories, anonymous!
        r_pick1 = tc_finder.post("/api/v1/bottles/pick", headers={"X-CSRF-Token": csrf_f})
        assert r_pick1.status_code == 200
        b1 = r_pick1.json()
        assert b1["picked_today"] is True
        assert b1["already_picked_today"] is False
        picked_id = b1["post"]["id"]
        assert picked_id in (w_p1, w_p2)
        assert b1["post"]["author"] is None

        # Second pick on SAME night -> returns exact same bottle (strictly 1/day!).
        r_pick_same = tc_finder.post("/api/v1/bottles/pick", headers={"X-CSRF-Token": csrf_f})
        assert r_pick_same.status_code == 200
        assert r_pick_same.json()["already_picked_today"] is True
        assert r_pick_same.json()["post"]["id"] == picked_id

        # Rule 3 now grants finder access to read, resonate, and reply to the picked bottle!
        assert tc_finder.get(f"/api/v1/posts/{picked_id}").status_code == 200
        assert (
            tc_finder.post(
                f"/api/v1/posts/{picked_id}/resonance",
                json={"kind": "warm_hug"},
                headers={"X-CSRF-Token": csrf_f},
            ).status_code
            == 201
        )
        # Other unpicked post remains 404!
        other_id = w_p2 if picked_id == w_p1 else w_p1
        assert tc_finder.get(f"/api/v1/posts/{other_id}").status_code == 404

        # Next night -> finder can pick the remaining unseen bottle!
        clock.advance(timedelta(days=1))
        r_pick2 = tc_finder.post("/api/v1/bottles/pick", headers={"X-CSRF-Token": csrf_f})
        assert r_pick2.status_code == 200
        assert r_pick2.json()["post"]["id"] == other_id

        # --- Time Capsule (Thư gửi chính mình tương lai) ---
        r_cap = tc_finder.post(
            "/api/v1/capsules",
            headers={"X-CSRF-Token": csrf_f, "Idempotency-Key": "cap-idem-1"},
            json={
                "title": "Gửi mình sau 7 ngày",
                "content": "Mong rằng 7 ngày tới bạn đã ngủ ngon hơn hôm nay.",
                "delay_days": 7,
            },
        )
        assert r_cap.status_code == 201
        cap_id = r_cap.json()["id"]
        assert r_cap.json()["is_unlocked"] is False

        # While sealed: list has ready_count=0, detail hides content (`content: null`), other user gets 404!
        assert tc_finder.get("/api/v1/capsules").json()["ready_count"] == 0
        sealed = tc_finder.get(f"/api/v1/capsules/{cap_id}").json()
        assert sealed["is_unlocked"] is False
        assert sealed["content"] is None
        assert tc_writer.get(f"/api/v1/capsules/{cap_id}").status_code == 404
        assert tc_writer.delete(f"/api/v1/capsules/{cap_id}", headers={"X-CSRF-Token": csrf_w}).status_code == 404
        assert tc_finder.get(f"/api/v1/capsules/{uuid4()}").status_code == 404

        # Advance 7 days -> capsule unlocks and reveals content!
        clock.advance(timedelta(days=7, minutes=1))
        lst_ready = tc_finder.get("/api/v1/capsules").json()
        assert lst_ready["ready_count"] == 1
        assert lst_ready["items"][0]["is_unlocked"] is True

        opened = tc_finder.get(f"/api/v1/capsules/{cap_id}").json()
        assert opened["is_unlocked"] is True
        assert opened["opened_at"] is not None
        assert opened["content"] == "Mong rằng 7 ngày tới bạn đã ngủ ngon hơn hôm nay."

        # Once opened, ready_count drops to 0.
        assert tc_finder.get("/api/v1/capsules").json()["ready_count"] == 0

        # Account deletion immediately wipes private time_capsules & daily_bottles.
        assert (
            tc_finder.request(
                "DELETE",
                "/api/v1/auth/me",
                json={"password": "StrongPassword123!"},
                headers={"X-CSRF-Token": csrf_f},
            ).status_code
            == 202
        )

    assert db_execute(test_db_url, "SELECT id FROM time_capsules WHERE id = %(id)s", {"id": cap_id}) == []

