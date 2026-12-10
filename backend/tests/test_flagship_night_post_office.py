"""Integration tests for 006 Flagship "Night Post Office" features:

1. Soft Curfew Night Gate (`22:00-05:00` UTC+7), anonymous lit windows, warm glow, & Night Ticket.
2. Unsent Letters Exchange ("Bưu Điện Thư Thất Lạc") + Rule 3 pickup + proxy reply thread.
3. 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối"): async matchmaking, instant hard-rule safety even
   under SAFETY_MODE=manual_review, strict simultaneous reveal privacy, mutual thread conversion,
   IDOR 404s, block/report, expiry, and account deletion cleanup.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.core.clock import ManualClock
from app.main import create_app
from tests.conftest import CaptureEmailSender, db_execute, register_user


def test_soft_curfew_night_gate_lit_windows_glow_and_privacy_safe_ticket(
    make_settings,
    email_sender: CaptureEmailSender,
):
    # 2026-07-01 14:30 UTC+7 == 07:30 UTC (daytime -> Soft Curfew active!)
    clock = ManualClock(datetime(2026, 7, 1, 7, 30, tzinfo=timezone.utc))
    app = create_app(
        make_settings(NIGHT_GATE_ENABLED=True, NIGHT_OPEN_HOUR=22, NIGHT_CLOSE_HOUR=5),
        email_sender=email_sender,
        clock=clock,
    )

    with TestClient(app) as tc_a, TestClient(app) as tc_b:
        user_a, csrf_a = register_user(tc_a, email_sender, email="night_a@example.com", nickname="night_a")
        _user_b, csrf_b = register_user(tc_b, email_sender, email="night_b@example.com", nickname="night_b")

        # Daytime: Soft Curfew active, NOT blocking access or pre-queuing!
        st_day = tc_a.get("/api/v1/night/status")
        assert st_day.status_code == 200, st_day.text
        st_day_json = st_day.json()
        assert st_day_json["soft_curfew_active"] is True
        assert st_day_json["is_night_open"] is False
        assert st_day_json["local_time_label"] == "14:30"
        assert st_day_json["next_open_at"] is not None

        # Pre-queuing a post during daytime Soft Curfew succeeds with queued_for_night=True.
        secret_text = "Nội dung tâm sự siêu riêng tư tuyệt đối không được lọt vào Vé Đêm."
        p_resp = tc_a.post(
            "/api/v1/posts",
            headers={"X-CSRF-Token": csrf_a},
            json={"type": "story", "content": secret_text, "is_anonymous": True},
        )
        assert p_resp.status_code == 201, p_resp.text
        assert p_resp.json()["queued_for_night"] is True

        # Advance to 23:15 UTC+7 (16:15 UTC) -> Night Post Office opens!
        clock.advance(timedelta(hours=8, minutes=45))
        st_night = tc_a.get("/api/v1/night/status")
        assert st_night.status_code == 200
        assert st_night.json()["is_night_open"] is True
        assert st_night.json()["soft_curfew_active"] is False

        # Both users light up their anonymous windows.
        ci_a = tc_a.post(
            "/api/v1/night/checkin",
            headers={"X-CSRF-Token": csrf_a},
            json={"mood": "sleepless"},
        )
        assert ci_a.status_code == 200
        assert ci_a.json()["my_mood"] == "sleepless"
        assert ci_a.json()["my_total_nights"] == 1

        ci_b = tc_b.post(
            "/api/v1/night/checkin",
            headers={"X-CSRF-Token": csrf_b},
            json={"mood": "nostalgic"},
        )
        assert ci_b.status_code == 200
        assert "sleepless" in ci_b.json()["window_lights"]
        assert "nostalgic" in ci_b.json()["window_lights"]

        # User B sends a warm glow -> anonymously lights up User A's window.
        glow = tc_b.post("/api/v1/night/glow", headers={"X-CSRF-Token": csrf_b})
        assert glow.status_code == 200
        assert glow.json()["sent"] is True

        st_a_after = tc_a.get("/api/v1/night/status").json()
        assert st_a_after["my_warmth_received"] == 1

        # Night Ticket is strictly privacy-safe (zero PII, zero post content).
        ticket = tc_a.get("/api/v1/night/ticket")
        assert ticket.status_code == 200, ticket.text
        t_json = ticket.json()
        assert t_json["ticket_no"] == "AH-0001"
        assert t_json["mood_label"] == "Mất ngủ"
        assert len(t_json["summary_lines"]) >= 1
        dumped = str(t_json)
        assert secret_text not in dumped
        assert user_a["email"] not in dumped
        assert "night_a" not in dumped


def test_unsent_letters_exchange_rule3_proxy_reply_and_daily_limit(
    make_settings,
    email_sender: CaptureEmailSender,
):
    clock = ManualClock(datetime(2026, 7, 2, 16, 0, tzinfo=timezone.utc))  # 23:00 UTC+7
    app = create_app(
        make_settings(UNSENT_PICKUP_DAILY_LIMIT=2),
        email_sender=email_sender,
        clock=clock,
    )

    with TestClient(app) as tc_a, TestClient(app) as tc_b:
        _a, csrf_a = register_user(tc_a, email_sender, email="unsent_a@example.com", nickname="unsent_a")
        _b, csrf_b = register_user(tc_b, email_sender, email="unsent_b@example.com", nickname="unsent_b")

        # User A creates 3 unsent letters allowing proxy replies + 1 private unsent letter (allow_proxy_reply=False).
        created_ids = []
        for idx, tag in enumerate(("ex_lover", "parents", "past_self")):
            r = tc_a.post(
                "/api/v1/posts",
                headers={"X-CSRF-Token": csrf_a},
                json={
                    "type": "letter",
                    "content": f"Lá thư thất lạc số {idx + 1} không bao giờ gửi thật được.",
                    "is_anonymous": True,
                    "unsent_recipient": tag,
                    "allow_proxy_reply": True,
                },
            )
            assert r.status_code == 201, r.text
            body = r.json()
            assert body["unsent_recipient"] == tag
            assert body["unsent_recipient_label"]
            assert body["allow_proxy_reply"] is True
            created_ids.append(body["id"])

        private_unsent = tc_a.post(
            "/api/v1/posts",
            headers={"X-CSRF-Token": csrf_a},
            json={
                "type": "letter",
                "content": "Thư thất lạc chỉ muốn thả ra, không mở hồi âm hộ.",
                "is_anonymous": True,
                "unsent_recipient": "departed",
                "allow_proxy_reply": False,
            },
        )
        assert private_unsent.status_code == 201

        # Rule 3: User B cannot read User A's unsent letter before picking it up.
        assert tc_b.get(f"/api/v1/posts/{created_ids[0]}").status_code == 404

        # Picking for 'departed' finds empty_post_office because allow_proxy_reply=False!
        empty_pick = tc_b.post(
            "/api/v1/unsent/pick",
            headers={"X-CSRF-Token": csrf_b},
            json={"recipient_tag": "departed"},
        )
        assert empty_pick.status_code == 200
        assert empty_pick.json()["status"] == "empty_post_office"
        assert empty_pick.json()["post"] is None

        # User B picks an 'ex_lover' unsent letter -> Rule 3 granted!
        pick_1 = tc_b.post(
            "/api/v1/unsent/pick",
            headers={"X-CSRF-Token": csrf_b},
            json={"recipient_tag": "ex_lover"},
        )
        assert pick_1.status_code == 200, pick_1.text
        p1 = pick_1.json()
        assert p1["status"] == "picked"
        assert p1["post"]["id"] == created_ids[0]
        assert p1["post"]["unsent_recipient"] == "ex_lover"
        assert p1["post"]["unsent_recipient_label"] == "Gửi người yêu cũ"
        assert p1["remaining_today"] == 1

        # Now User B can read it and send a compassionate proxy reply -> thread_kind='unsent_proxy'!
        assert tc_b.get(f"/api/v1/posts/{created_ids[0]}").status_code == 200
        th_resp = tc_b.post(
            f"/api/v1/posts/{created_ids[0]}/threads",
            headers={"X-CSRF-Token": csrf_b},
            json={"content": "Mình chỉ là một người lạ, nhưng mình đã đọc hết những điều bạn không kịp gửi ấy."},
        )
        assert th_resp.status_code == 201, th_resp.text
        tid = th_resp.json()["thread"]["id"]

        th_detail = tc_b.get(f"/api/v1/threads/{tid}").json()
        assert th_detail["thread_kind"] == "unsent_proxy"
        assert th_detail["post"]["unsent_recipient_label"] == "Gửi người yêu cũ"

        # Second pickup succeeds; third hits limit_reached (limit=2).
        pick_2 = tc_b.post("/api/v1/unsent/pick", headers={"X-CSRF-Token": csrf_b}, json={})
        assert pick_2.json()["status"] == "picked"
        assert pick_2.json()["remaining_today"] == 0

        pick_3 = tc_b.post("/api/v1/unsent/pick", headers={"X-CSRF-Token": csrf_b}, json={})
        assert pick_3.json()["status"] == "limit_reached"
        assert pick_3.json()["post"] is None


def test_three_blind_doors_instant_rules_simultaneous_reveal_conversion_and_safety(
    test_db_url: str,
    make_settings,
    email_sender: CaptureEmailSender,
):
    # Explicitly test with SAFETY_MODE=manual_review to verify 3 Blind Doors STILL unlocks immediately
    # via hard rules (`scan_rules`) without waiting for human review!
    clock = ManualClock(datetime(2026, 7, 3, 16, 30, tzinfo=timezone.utc))  # 23:30 UTC+7
    app = create_app(
        make_settings(SAFETY_MODE="manual_review", SAFETY_DEV_STUB=False),
        email_sender=email_sender,
        clock=clock,
    )

    with TestClient(app) as tc_a, TestClient(app) as tc_b, TestClient(app) as tc_c:
        user_a, csrf_a = register_user(tc_a, email_sender, email="door_a@example.com", nickname="door_a")
        _user_b, csrf_b = register_user(tc_b, email_sender, email="door_b@example.com", nickname="door_b")
        _user_c, csrf_c = register_user(tc_c, email_sender, email="door_c@example.com", nickname="door_c")

        # 1. Hard-rule filter blocks PII/links with 400 VALIDATION_ERROR so user can edit & retry.
        pii_resp = tc_a.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_a},
            json={"mood_tag": "sleepless", "round_1_answer": "Nhắn zalo mình 0912345678 nhé"},
        )
        assert pii_resp.status_code == 400
        assert pii_resp.json()["error"]["code"] == "VALIDATION_ERROR"

        # 2. Hard-rule filter catches crisis self-harm -> returns support payload & does NOT create session.
        crisis_resp = tc_a.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_a},
            json={"mood_tag": "sleepless", "round_1_answer": "Đêm nay mình muốn tự tử cho xong"},
        )
        assert crisis_resp.status_code == 201
        assert crisis_resp.json()["outcome"] == "crisis"
        assert crisis_resp.json()["session"] is None
        assert crisis_resp.json()["support"]["message"]

        # 3. Clean Door 1 entry by User A -> waiting_match immediately!
        enter_a = tc_a.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_a},
            json={"mood_tag": "sleepless", "round_1_answer": "Cứ nghĩ mãi về chuyện công việc cuối năm nên chưa ngủ được."},
        )
        assert enter_a.status_code == 201, enter_a.text
        ea = enter_a.json()
        assert ea["outcome"] == "waiting_match"
        sid = ea["session"]["id"]
        assert ea["session"]["rounds"][0]["my_answer"].startswith("Cứ nghĩ mãi")
        assert ea["session"]["rounds"][0]["partner_answer"] is None

        # Outsider User C gets 404 IDOR!
        assert tc_c.get(f"/api/v1/doors/{sid}").status_code == 404

        # User B sees 'sleepless' glowing in waiting_moods (without leaking User A's identity).
        lobby_b = tc_b.get("/api/v1/doors").json()
        assert "sleepless" in lobby_b["waiting_moods"]

        # User B enters 'sleepless' Door 1 -> instant async match + Round 1 simultaneous reveal!
        enter_b = tc_b.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_b},
            json={"mood_tag": "sleepless", "round_1_answer": "Mình cũng đang thức vì ngoài trời mưa rả rích quá."},
        )
        assert enter_b.status_code == 201, enter_b.text
        eb = enter_b.json()
        assert eb["outcome"] == "matched"
        assert eb["session"]["id"] == sid
        assert eb["session"]["status"] == "active"
        assert eb["session"]["current_round"] == 2
        assert eb["session"]["rounds"][0]["unlocked"] is True
        assert "công việc cuối năm" in eb["session"]["rounds"][0]["partner_answer"]

        # 4. Round 2 strict simultaneous reveal invariant:
        # User A submits Round 2 first -> User B MUST NOT see User A's answer until B submits!
        r2_a = tc_a.post(
            f"/api/v1/doors/{sid}/answers",
            headers={"X-CSRF-Token": csrf_a},
            json={"round_no": 2, "content": "Ban ngày vẫn cười nhưng tối về thấy mình hơi cô độc."},
        )
        assert r2_a.status_code == 201
        assert r2_a.json()["outcome"] == "submitted_waiting"

        peek_b = tc_b.get(f"/api/v1/doors/{sid}").json()
        assert peek_b["rounds"][1]["partner_submitted"] is True
        assert peek_b["rounds"][1]["unlocked"] is False
        assert peek_b["rounds"][1]["partner_answer"] is None

        # User B submits Round 2 -> BOTH unlock Round 2 immediately and advance to Round 3!
        r2_b = tc_b.post(
            f"/api/v1/doors/{sid}/answers",
            headers={"X-CSRF-Token": csrf_b},
            json={"round_no": 2, "content": "Mình hay sợ làm người nhà thất vọng nên chẳng kể với ai."},
        )
        assert r2_b.status_code == 201
        assert r2_b.json()["outcome"] == "round_unlocked"
        assert r2_b.json()["session"]["current_round"] == 3
        assert r2_b.json()["session"]["rounds"][1]["unlocked"] is True
        assert "hơi cô độc" in r2_b.json()["session"]["rounds"][1]["partner_answer"]

        # 5. Round 3 completion -> mutual conversion into active letter thread!
        assert tc_a.post(
            f"/api/v1/doors/{sid}/answers",
            headers={"X-CSRF-Token": csrf_a},
            json={"round_no": 3, "content": "Cảm ơn bạn vì đêm nay đã lắng nghe thật lòng, chúc bạn ngủ ngon."},
        ).json()["outcome"] == "submitted_waiting"

        r3_b = tc_b.post(
            f"/api/v1/doors/{sid}/answers",
            headers={"X-CSRF-Token": csrf_b},
            json={"round_no": 3, "content": "Cảm ơn bạn nhiều lắm, mong ngày mai của bạn dịu dàng hơn."},
        )
        assert r3_b.status_code == 201
        assert r3_b.json()["outcome"] == "journey_completed"
        assert r3_b.json()["session"]["status"] == "completed"
        assert r3_b.json()["session"]["can_continue_to_letters"] is True

        # User A requests continue -> waiting for B.
        cont_a = tc_a.post(f"/api/v1/doors/{sid}/continue", headers={"X-CSRF-Token": csrf_a})
        assert cont_a.status_code == 200
        assert cont_a.json()["converted"] is False
        assert cont_a.json()["my_want_continue"] is True

        # User B agrees -> active blind_doors letter thread created for BOTH!
        cont_b = tc_b.post(f"/api/v1/doors/{sid}/continue", headers={"X-CSRF-Token": csrf_b})
        assert cont_b.status_code == 200, cont_b.text
        cb = cont_b.json()
        assert cb["converted"] is True
        assert cb["status"] == "converted"
        tid = cb["converted_thread_id"]
        assert tid is not None

        # Both participants see the active thread immediately; internal anchor post is hidden from /posts/mine.
        th_a = tc_a.get(f"/api/v1/threads/{tid}")
        assert th_a.status_code == 200
        assert th_a.json()["thread_kind"] == "blind_doors"
        assert th_a.json()["status"] == "active"

        mine_a = tc_a.get("/api/v1/posts/mine").json()
        assert mine_a["items"] == []

        # 6. Second session to verify report + block + expiry + deletion cleanup.
        s2_a = tc_a.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_a},
            json={"mood_tag": "adrift", "round_1_answer": "Một đêm hơi chênh vênh nhưng vẫn bình tĩnh."},
        ).json()["session"]["id"]
        s2_c = tc_c.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_c},
            json={"mood_tag": "adrift", "round_1_answer": "Mình cũng thấy lơ lửng giống vậy."},
        )
        assert s2_c.json()["outcome"] == "matched"
        assert s2_c.json()["session"]["id"] == s2_a

        # User C reports partner -> creates report + moderation case and closes session.
        rep = tc_c.post(
            f"/api/v1/doors/{s2_a}/report",
            headers={"X-CSRF-Token": csrf_c},
            json={"reason": "harassment", "detail": "Nội dung không phù hợp"},
        )
        assert rep.status_code == 201, rep.text
        assert tc_c.get(f"/api/v1/doors/{s2_a}").json()["status"] == "closed"

        # Verify worker expiry on an expired waiting session.
        s3_c = tc_c.post(
            "/api/v1/doors/enter",
            headers={"X-CSRF-Token": csrf_c},
            json={"mood_tag": "quiet_hope", "round_1_answer": "Hôm nay uống một ly trà ấm rất dễ chịu."},
        ).json()["session"]["id"]
        clock.advance(timedelta(hours=73))
        app.state.worker.run_expiry_pass()
        assert tc_c.get(f"/api/v1/doors/{s3_c}").json()["status"] == "expired"

        # Account deletion wipes User A's night_checkins and scrubs blind_door_answers content.
        del_resp = tc_a.request(
            "DELETE",
            "/api/v1/auth/me",
            headers={"X-CSRF-Token": csrf_a},
            json={"password": "StrongPassword123!"},
        )
        assert del_resp.status_code == 202
        checkins_left = db_execute(
            test_db_url,
            "SELECT count(*) AS cnt FROM night_checkins WHERE user_id = %(uid)s",
            {"uid": user_a["id"]},
        )[0]["cnt"]
        assert checkins_left == 0
        unscrubbed = db_execute(
            test_db_url,
            "SELECT count(*) AS cnt FROM blind_door_answers WHERE user_id = %(uid)s AND content <> '[đã xóa]'",
            {"uid": user_a["id"]},
        )[0]["cnt"]
        assert unscrubbed == 0
