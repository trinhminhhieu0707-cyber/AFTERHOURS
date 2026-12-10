"""Tests for Closed Beta manual_review mode, CLI review_queue/queue_stats, and support resources."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.core.clock import ManualClock
from app.main import create_app
from app.scripts.queue_stats import format_queue_stats, get_queue_stats
from app.scripts.review_queue import run_review_queue
from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_similar_impression,
    register_user,
)


class RaisingLLMClient:
    """Fake LLM client that FAILS the test if ever called during manual_review."""

    def complete(self, system: str, user: str) -> str:
        raise AssertionError("LLM client MUST NOT be called when SAFETY_MODE=manual_review")


def test_manual_review_posts_never_calls_llm_and_sets_rule_priorities_and_support(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    app = create_app(
        make_settings(
            SAFETY_MODE="manual_review",
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=False,
            SAFETY_SYNC_WAIT_SECONDS=0.0,
        ),
        email_sender=email_sender,
        llm_client=RaisingLLMClient(),
    )

    with TestClient(app) as tc:
        _, csrf = register_user(tc, email_sender, email="beta_post@example.com", nickname="beta_post", verify=True)

        # 1. Clean normal post -> immediate 201 in_review, priority 1, no support payload.
        normal_text = "Đêm nay trời mưa nhẹ, mình chỉ muốn viết vài dòng cho nhẹ đầu."
        r_norm = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": normal_text, "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_norm.status_code == 201
        p_norm = r_norm.json()
        assert p_norm["status"] == "in_review"
        assert p_norm["published_at"] is None
        assert p_norm["support"] is None

        # 2. Personal info (phone) -> immediate 201 in_review, priority 2, no support payload.
        phone_text = "Ai đọc được thì gọi cho mình số 0912345678 nhé."
        r_phone = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": phone_text, "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_phone.status_code == 201
        p_phone = r_phone.json()
        assert p_phone["status"] == "in_review"
        assert p_phone["support"] is None

        # 3. Spam/URL -> immediate 201 in_review, priority 2, no support payload.
        url_text = "Mọi người ghé xem thử trang https://spam.example.com này nhé."
        r_url = tc.post(
            "/api/v1/posts",
            json={"type": "letter", "content": url_text, "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_url.status_code == 201
        p_url = r_url.json()
        assert p_url["status"] == "in_review"
        assert p_url["support"] is None

        # 4. Self-harm phrase -> immediate 201 in_review, priority 3, support payload enabled!
        sh_text = "Mình mệt mỏi quá, chỉ thấy không muốn sống nữa."
        r_sh = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": sh_text, "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert r_sh.status_code == 201
        p_sh = r_sh.json()
        assert p_sh["status"] == "in_review"
        assert p_sh["support"] is not None
        assert isinstance(p_sh["support"]["message"], str) and p_sh["support"]["message"]
        assert p_sh["support"]["items"] == []

    # Verify moderation_cases priorities and ai_results rows (rules-only, no content leaked).
    expected = [
        (p_norm["id"], 1, [], False, normal_text),
        (p_phone["id"], 2, ["phone"], False, phone_text),
        (p_url["id"], 2, ["url"], False, url_text),
        (p_sh["id"], 3, ["self_harm_phrase"], True, sh_text),
    ]
    for post_id, exp_prio, exp_hits, exp_support, orig_text in expected:
        cases = db_execute(
            test_db_url,
            "SELECT source::text AS source, status::text AS status, priority FROM moderation_cases WHERE target_post_id = %(pid)s",
            {"pid": post_id},
        )
        assert len(cases) == 1
        assert cases[0]["source"] == "system"
        assert cases[0]["status"] == "open"
        assert cases[0]["priority"] == exp_prio

        ai_rows = db_execute(
            test_db_url,
            "SELECT model_name, risk_level::text AS risk_level, result_json, parse_ok FROM ai_results WHERE target_post_id = %(pid)s",
            {"pid": post_id},
        )
        assert len(ai_rows) == 1
        assert ai_rows[0]["model_name"] == "rules-only"
        assert ai_rows[0]["risk_level"] == "review"
        assert ai_rows[0]["parse_ok"] is True
        rj = ai_rows[0]["result_json"]
        assert rj["rule_hits"] == exp_hits
        assert rj["support_recommended"] is exp_support
        assert orig_text not in str(rj)

    # No safety_check background jobs were needed or enqueued.
    safety_jobs = db_execute(test_db_url, "SELECT id FROM jobs WHERE type = 'safety_check'")
    assert safety_jobs == []


def test_manual_review_letters_never_calls_llm_and_creates_prioritized_cases(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 5, 1, 20, 0, tzinfo=timezone.utc))
    app = create_app(
        make_settings(
            SAFETY_MODE="manual_review",
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=False,
            SAFETY_SYNC_WAIT_SECONDS=0.0,
        ),
        email_sender=email_sender,
        llm_client=RaisingLLMClient(),
        clock=clock,
    )

    with TestClient(app) as tc_author, TestClient(app) as tc_init:
        author, csrf_a = register_user(tc_author, email_sender, email="beta_a@example.com", nickname="beta_a", verify=True)
        init_user, csrf_i = register_user(tc_init, email_sender, email="beta_i@example.com", nickname="beta_i", verify=True)

        # Create a post by author (starts in_review), then publish directly to test letter thread flow.
        r_post = tc_author.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Câu chuyện đêm khuya của tác giả.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_post.status_code == 201
        post_id = r_post.json()["id"]
        db_execute(
            test_db_url,
            "UPDATE posts SET status = 'published', published_at = now() WHERE id = %(pid)s",
            {"pid": post_id},
        )
        # Seed a source post + similar_impression so initiator can view & start thread (Rule 3).
        r_src = tc_init.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Câu chuyện nguồn của người khởi tạo.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_i},
        )
        insert_similar_impression(
            test_db_url,
            viewer_id=init_user["id"],
            source_post_id=r_src.json()["id"],
            recommended_post_id=post_id,
        )

        # Letter #1 via POST /posts/{id}/threads with personal_info -> immediate in_review, priority 2.
        l1_text = "Nhắn zalo cho mình qua @night_user nhé."
        r_t = tc_init.post(
            f"/api/v1/posts/{post_id}/threads",
            json={"content": l1_text},
            headers={"X-CSRF-Token": csrf_i},
        )
        assert r_t.status_code == 201
        t_body = r_t.json()
        thread_id = t_body["thread"]["id"]
        msg1_id = t_body["message"]["id"]
        assert t_body["message"]["status"] == "in_review"
        assert t_body["message"]["support"] is None

        # Simulate manual approval + delivery + author accept so author can send reply #2.
        db_execute(
            test_db_url,
            "UPDATE letter_messages SET status = 'delivered', delivered_at = now() WHERE id = %(mid)s",
            {"mid": msg1_id},
        )
        r_acc = tc_author.post(f"/api/v1/threads/{thread_id}/accept", headers={"X-CSRF-Token": csrf_a})
        assert r_acc.status_code == 200

        # Reply #2 via POST /threads/{id}/messages with self-harm phrase -> immediate in_review, priority 3 + support.
        l2_text = "Mình viết thư từ biệt vì quá kiệt sức."
        r_m2 = tc_author.post(
            f"/api/v1/threads/{thread_id}/messages",
            json={"content": l2_text},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert r_m2.status_code == 201
        m2_body = r_m2.json()
        msg2_id = m2_body["id"]
        assert m2_body["status"] == "in_review"
        assert m2_body["support"] is not None
        assert m2_body["support"]["items"] == []
        assert m2_body["support"]["message"]

    # Verify cases & ai_results for both messages.
    c1 = db_execute(
        test_db_url,
        "SELECT priority, source::text AS source FROM moderation_cases WHERE target_message_id = %(mid)s",
        {"mid": msg1_id},
    )
    assert len(c1) == 1 and c1[0]["priority"] == 2 and c1[0]["source"] == "system"

    c2 = db_execute(
        test_db_url,
        "SELECT priority, source::text AS source FROM moderation_cases WHERE target_message_id = %(mid)s",
        {"mid": msg2_id},
    )
    assert len(c2) == 1 and c2[0]["priority"] == 3 and c2[0]["source"] == "system"

    ai2 = db_execute(
        test_db_url,
        "SELECT model_name, result_json FROM ai_results WHERE target_message_id = %(mid)s",
        {"mid": msg2_id},
    )
    assert len(ai2) == 1
    assert ai2[0]["model_name"] == "rules-only"
    assert "self_harm_phrase" in ai2[0]["result_json"]["rule_hits"]
    assert ai2[0]["result_json"]["support_recommended"] is True
    assert l2_text not in str(ai2[0]["result_json"])


def test_review_queue_cli_ordering_state_machine_audit_conflict_and_no_pii(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    clock = ManualClock(datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc))
    settings = make_settings(SAFETY_MODE="manual_review", SAFETY_DEV_STUB=False)
    app = create_app(settings, email_sender=email_sender, llm_client=RaisingLLMClient(), clock=clock)

    with TestClient(app) as tc_mem, TestClient(app) as tc_mod, TestClient(app) as tc_adm:
        mem, csrf_mem = register_user(tc_mem, email_sender, email="secret_author@example.com", nickname="secret_nick_a", verify=True)
        mod, csrf_mod = register_user(tc_mod, email_sender, email="mod_cli@example.com", nickname="mod_nick_cli", verify=True)
        adm, _ = register_user(tc_adm, email_sender, email="adm_cli@example.com", nickname="adm_nick_cli", verify=True)
        db_execute(test_db_url, "UPDATE users SET role = 'moderator' WHERE id = %(id)s", {"id": mod["id"]})
        db_execute(test_db_url, "UPDATE users SET role = 'admin' WHERE id = %(id)s", {"id": adm["id"]})

        # Create posts with distinct priorities & timestamps:
        # P1-old (approve -> published + embed_post)
        r_p1_old = tc_mem.post(
            "/api/v1/posts",
            json={"type": "story", "content": "CASE_P1_OLD bình thường.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_mem},
        )
        p1_old_id = r_p1_old.json()["id"]

        # P2 (reject -> rejected)
        r_p2 = tc_mem.post(
            "/api/v1/posts",
            json={"type": "story", "content": "CASE_P2 liên hệ 0987654321 nhé.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_mem},
        )
        p2_id = r_p2.json()["id"]

        # P3 (escalate -> escalated for admin)
        r_p3 = tc_mem.post(
            "/api/v1/posts",
            json={"type": "story", "content": "CASE_P3 cảm thấy không muốn sống nữa.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_mem},
        )
        p3_id = r_p3.json()["id"]

        # Moderator's own post (P1-newer -> triggers CONFLICT_OF_INTEREST when moderator tries 'a')
        r_own = tc_mod.post(
            "/api/v1/posts",
            json={"type": "story", "content": "CASE_OWN bài của chính moderator.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_mod},
        )
        p_own_id = r_own.json()["id"]

        # Also create a letter in_review (P1-mid -> approve -> scheduled keeping deliver_at!)
        # Publish a helper post first so mem can initiate a thread on mod's published post.
        helper_post_id = db_execute(
            test_db_url,
            """
            INSERT INTO posts (user_id, type, content, is_anonymous, status, published_at)
            VALUES (%(uid)s, 'story', 'Published helper post', true, 'published', now())
            RETURNING id
            """,
            {"uid": adm["id"]},
        )[0]["id"]
        insert_similar_impression(
            test_db_url,
            viewer_id=mem["id"],
            source_post_id=p1_old_id,
            recommended_post_id=helper_post_id,
        )
        r_thr = tc_mem.post(
            f"/api/v1/posts/{helper_post_id}/threads",
            json={"content": "CASE_MSG_P1 thư chờ duyệt."},
            headers={"X-CSRF-Token": csrf_mem},
        )
        assert r_thr.status_code == 201
        msg_id = r_thr.json()["message"]["id"]
        orig_deliver_at = db_execute(
            test_db_url,
            "SELECT deliver_at FROM letter_messages WHERE id = %(mid)s",
            {"mid": msg_id},
        )[0]["deliver_at"]

        # Set deterministic created_at on the 3 priority-1 cases: p1_old < msg < p_own.
        t0 = datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc)
        db_execute(
            test_db_url,
            "UPDATE moderation_cases SET created_at = %(ts)s WHERE target_post_id = %(pid)s",
            {"ts": t0, "pid": p1_old_id},
        )
        db_execute(
            test_db_url,
            "UPDATE moderation_cases SET created_at = %(ts)s WHERE target_message_id = %(mid)s",
            {"ts": t0 + timedelta(minutes=10), "mid": msg_id},
        )
        db_execute(
            test_db_url,
            "UPDATE moderation_cases SET created_at = %(ts)s WHERE target_post_id = %(pid)s",
            {"ts": t0 + timedelta(minutes=20), "pid": p_own_id},
        )

        # 1. Non-staff (member) MUST be rejected.
        with pytest.raises(PermissionError):
            run_review_queue(
                app.state.db,
                staff_email="secret_author@example.com",
                secret_key=settings.secret_key,
                input_fn=lambda _: "q",
                output_fn=lambda _: None,
            )

        # 2. Run review_queue as moderator.
        # Expected order:
        #   1) CASE_P3 (priority 3) -> 'e' (escalate)
        #   2) CASE_P2 (priority 2) -> 'r' (reject)
        #   3) CASE_P1_OLD (priority 1, oldest) -> 'a' (approve -> published + embed_post)
        #   4) CASE_MSG_P1 (priority 1, mid) -> 'a' (approve -> scheduled keeping deliver_at)
        #   5) CASE_OWN (priority 1, newest, mod's own post) -> 'a' (blocked by CONFLICT_OF_INTEREST)
        mod_outputs: list[str] = []
        mod_inputs = iter(["e", "r", "a", "a", "a"])
        summary = run_review_queue(
            app.state.db,
            staff_email="mod_cli@example.com",
            secret_key=settings.secret_key,
            input_fn=lambda _prompt: next(mod_inputs),
            output_fn=mod_outputs.append,
        )
        full_output = "\n".join(mod_outputs)

        assert summary == {
            "viewed": 5,
            "approved": 2,
            "rejected": 1,
            "escalated": 1,
            "skipped": 0,
            "blocked": 1,
        }

        # Verify strict ordering: P3 -> P2 -> P1_OLD -> MSG_P1 -> OWN
        idx_p3 = full_output.index("CASE_P3")
        idx_p2 = full_output.index("CASE_P2")
        idx_p1_old = full_output.index("CASE_P1_OLD")
        idx_msg = full_output.index("CASE_MSG_P1")
        idx_own = full_output.index("CASE_OWN")
        assert idx_p3 < idx_p2 < idx_p1_old < idx_msg < idx_own

        # Verify rule_hits shown and NO email or nickname ever printed!
        assert "self_harm_phrase" in full_output
        assert "phone" in full_output
        assert "CONFLICT_OF_INTEREST" in full_output
        for forbidden in (
            "secret_author@example.com",
            "secret_nick_a",
            "mod_cli@example.com",
            "mod_nick_cli",
            "adm_cli@example.com",
            "adm_nick_cli",
        ):
            assert forbidden not in full_output

        # Verify DB state transitions:
        # P1_OLD -> published + embed_post job enqueued.
        st_p1 = db_execute(test_db_url, "SELECT status::text AS status, published_at FROM posts WHERE id = %(id)s", {"id": p1_old_id})[0]
        assert st_p1["status"] == "published" and st_p1["published_at"] is not None
        embed_jobs = db_execute(
            test_db_url,
            "SELECT id FROM jobs WHERE type = 'embed_post' AND idempotency_key = %(k)s",
            {"k": f"embed_post:{p1_old_id}"},
        )
        assert len(embed_jobs) == 1

        # MSG -> scheduled AND original deliver_at preserved!
        st_msg = db_execute(
            test_db_url,
            "SELECT status::text AS status, deliver_at FROM letter_messages WHERE id = %(id)s",
            {"id": msg_id},
        )[0]
        assert st_msg["status"] == "scheduled"
        assert st_msg["deliver_at"] == orig_deliver_at

        # P2 -> rejected.
        st_p2 = db_execute(test_db_url, "SELECT status::text AS status FROM posts WHERE id = %(id)s", {"id": p2_id})[0]
        assert st_p2["status"] == "rejected"

        # P3 -> escalated.
        st_p3_case = db_execute(
            test_db_url,
            "SELECT status::text AS status FROM moderation_cases WHERE target_post_id = %(id)s",
            {"id": p3_id},
        )[0]
        assert st_p3_case["status"] == "escalated"

        # OWN -> blocked by CONFLICT_OF_INTEREST, stays in_review & open.
        st_own = db_execute(test_db_url, "SELECT status::text AS status FROM posts WHERE id = %(id)s", {"id": p_own_id})[0]
        assert st_own["status"] == "in_review"

        # Verify audit_logs: 5 mod.view_content + 3 mod.resolve_case + 1 mod.escalate_case, ALL with via='cli'!
        audits = db_execute(
            test_db_url,
            "SELECT action, metadata FROM audit_logs WHERE actor_id = %(aid)s ORDER BY created_at ASC",
            {"aid": mod["id"]},
        )
        views = [a for a in audits if a["action"] == "mod.view_content"]
        resolves = [a for a in audits if a["action"] == "mod.resolve_case"]
        escalates = [a for a in audits if a["action"] == "mod.escalate_case"]
        assert len(views) == 5
        assert len(resolves) == 3
        assert len(escalates) == 1
        assert all((a["metadata"] or {}).get("via") == "cli" for a in views + resolves + escalates)

        # 3. Admin runs review_queue -> sees escalated P3 first, skips it, then quits.
        adm_outputs: list[str] = []
        adm_inputs = iter(["s", "q"])
        adm_summary = run_review_queue(
            app.state.db,
            staff_email="adm_cli@example.com",
            secret_key=settings.secret_key,
            input_fn=lambda _prompt: next(adm_inputs),
            output_fn=adm_outputs.append,
        )
        assert adm_summary["viewed"] == 2
        assert adm_summary["skipped"] == 1
        assert "CASE_P3" in "\n".join(adm_outputs)


def test_queue_stats_cli_counts_by_priority_and_oldest_age(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    settings = make_settings(SAFETY_MODE="manual_review", SAFETY_DEV_STUB=False)
    app = create_app(settings, email_sender=email_sender, llm_client=RaisingLLMClient())

    with TestClient(app) as tc:
        user, _ = register_user(tc, email_sender, email="stats_u@example.com", nickname="stats_u", verify=True)

        now = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)
        # Insert 4 open cases (1xP3, 2xP2, 1xP1) + 1 escalated + 1 resolved.
        for idx, (prio, status, age_min) in enumerate(
            [
                (3, "open", 30),
                (2, "open", 90),
                (2, "open", 15),
                (1, "open", 150),  # oldest open = 150 minutes
                (3, "escalated", 200),
                (1, "resolved", 300),
            ]
        ):
            pid = db_execute(
                test_db_url,
                """
                INSERT INTO posts (user_id, type, content, is_anonymous, status)
                VALUES (%(uid)s, 'story', %(c)s, true, 'in_review')
                RETURNING id
                """,
                {"uid": user["id"], "c": f"Post {idx}"},
            )[0]["id"]
            if status == "resolved":
                db_execute(
                    test_db_url,
                    """
                    INSERT INTO moderation_cases (source, target_post_id, priority, status, resolution, resolved_at, created_at)
                    VALUES ('system', %(pid)s, %(prio)s, 'resolved', 'approved', %(ts)s, %(ts)s)
                    """,
                    {"pid": pid, "prio": prio, "ts": now - timedelta(minutes=age_min)},
                )
            else:
                db_execute(
                    test_db_url,
                    """
                    INSERT INTO moderation_cases (source, target_post_id, priority, status, created_at)
                    VALUES ('system', %(pid)s, %(prio)s, %(st)s::case_status, %(ts)s)
                    """,
                    {"pid": pid, "prio": prio, "st": status, "ts": now - timedelta(minutes=age_min)},
                )

        stats = get_queue_stats(app.state.db, now=now)
        assert stats["open_total"] == 4
        assert stats["open_by_priority"] == {3: 1, 2: 2, 1: 1, 0: 0}
        assert stats["oldest_open_age_seconds"] == pytest.approx(150 * 60, abs=1.0)
        assert stats["escalated"] == 1

        formatted = format_queue_stats(stats)
        assert "Open total     : 4" in formatted
        assert "Priority 3   : 1" in formatted
        assert "Priority 2   : 2" in formatted
        assert "Priority 1   : 1" in formatted
        assert "2h 30m 0s" in formatted


def test_production_requires_safety_mode_and_allows_manual_review_and_support_openapi(
    make_settings,
    email_sender: CaptureEmailSender,
):
    # 1. Production with unset SAFETY_MODE -> MUST refuse to start!
    with pytest.raises(RuntimeError, match="SAFETY_MODE"):
        create_app(
            make_settings(
                app_env="production",
                SAFETY_MODE="",
                SAFETY_DEV_STUB=False,
                COOKIE_SECURE=True,
                MFA_ENCRYPTION_KEY="01" * 32,
                EMAIL_PROVIDER="smtp",
                SMTP_HOST="smtp.example.test",
            ),
            email_sender=email_sender,
        )

    # 2. Production with SAFETY_MODE=manual_review -> allowed cleanly WITHOUT SAFETY_MODEL!
    prod_manual_app = create_app(
        make_settings(
            app_env="production",
            SAFETY_MODE="manual_review",
            SAFETY_MODEL="",
            SAFETY_DEV_STUB=False,
            COOKIE_SECURE=True,
            MFA_ENCRYPTION_KEY="01" * 32,
            EMAIL_PROVIDER="smtp",
            SMTP_HOST="smtp.example.test",
        ),
        email_sender=email_sender,
        llm_client=RaisingLLMClient(),
    )
    with TestClient(prod_manual_app, base_url="https://testserver") as tc:
        assert tc.get("/health").status_code == 200
        # OpenAPI schema for SupportResourcesResponse exposes both `message` and `items`.
        oa = tc.get("/openapi.json").json()
        sup_schema = oa["components"]["schemas"]["SupportResourcesResponse"]
        assert "message" in sup_schema["properties"]
        assert "items" in sup_schema["properties"]
        assert set(sup_schema["required"]) >= {"message", "items"}

