"""Phase 2b tests: jobs worker (FOR UPDATE SKIP LOCKED), Safety Agent integration, policy engine, crisis payload, and letter safety."""
from __future__ import annotations

import json
import time
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.ai.safety.safety_agent import load_system_prompt, prompt_version
from app.core.jobs import JOB_EMBED_POST, JOB_SAFETY_CHECK, enqueue_job
from app.core.safety_service import SafetyService, enqueue_message_safety_job
from app.core.state_machine import (
    InvalidStateTransitionError,
    validate_message_transition,
    validate_post_transition,
    validate_thread_transition,
)
from app.db.pool import Database
from app.main import create_app
from app.worker import JobWorker
from tests.conftest import (
    CaptureEmailSender,
    db_execute,
    insert_similar_impression,
    insert_thread_and_message,
    register_user,
)


class StubLLMClient:
    def __init__(self, response: str | Exception, *, delay_seconds: float = 0.0) -> None:
        self._response = response
        self._delay = delay_seconds

    def complete(self, system: str, user: str) -> str:
        if self._delay > 0:
            time.sleep(self._delay)
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def _json_resp(
    *,
    risk_level: str = "none",
    categories: list[str] | None = None,
    support_recommended: bool = False,
    confidence: str = "high",
    reason: str = "Safe content",
) -> str:
    return json.dumps(
        {
            "risk_level": risk_level,
            "categories": categories or [],
            "support_recommended": support_recommended,
            "confidence": confidence,
            "reason": reason,
        }
    )


def test_state_machine_enforces_valid_and_rejects_invalid_transitions():
    validate_post_transition("pending", "published")
    validate_post_transition("pending", "in_review")
    validate_post_transition("pending", "crisis")
    validate_post_transition("in_review", "published")
    validate_post_transition("crisis", "in_review")
    with pytest.raises(InvalidStateTransitionError):
        validate_post_transition("removed", "published")
    with pytest.raises(InvalidStateTransitionError):
        validate_post_transition("crisis", "published")

    validate_thread_transition("pending", "active")
    validate_thread_transition("active", "blocked")
    with pytest.raises(InvalidStateTransitionError):
        validate_thread_transition("blocked", "active")

    validate_message_transition("pending", "scheduled")
    validate_message_transition("pending", "in_review")
    validate_message_transition("pending", "rejected")
    validate_message_transition("scheduled", "delivered")
    with pytest.raises(InvalidStateTransitionError):
        validate_message_transition("rejected", "scheduled")
    with pytest.raises(InvalidStateTransitionError):
        validate_message_transition("delivered", "cancelled")


def test_worker_jobs_skip_locked_idempotency_and_retries(test_db_url: str):
    db = Database(test_db_url)
    db.open()
    try:
        # Enqueue with idempotency_key deduplicates.
        with db.connection() as conn:
            with conn.cursor() as cur:
                j1 = enqueue_job(
                    cur,
                    job_type="custom_test",
                    payload={"n": 1},
                    idempotency_key="dedup-key-1",
                    max_attempts=2,
                )
                j2 = enqueue_job(
                    cur,
                    job_type="custom_test",
                    payload={"n": 1},
                    idempotency_key="dedup-key-1",
                    max_attempts=2,
                )
            conn.commit()
        assert j1 is not None
        assert j2 is None

        safety = SafetyService(llm_client=StubLLMClient(_json_resp()), model_name="stub-model")
        worker = JobWorker(db, safety, worker_id="test-worker")

        # Register failing handler to verify retry -> failed transition.
        def always_fail(job):
            raise RuntimeError("transient_error_should_not_leak_content")

        worker.register_handler("custom_test", always_fail)
        assert worker.run_once(job_types=("custom_test",)) is True

        row1 = db_execute(test_db_url, "SELECT status::text AS status, attempts, last_error FROM jobs WHERE id = %(id)s", {"id": j1})[0]
        assert row1["status"] == "queued"
        assert row1["attempts"] == 1
        assert row1["last_error"] == "RuntimeError"

        # Fast-forward run_at so 2nd attempt runs immediately and hits max_attempts=2 -> failed.
        db_execute(test_db_url, "UPDATE jobs SET run_at = now() - interval '1 second' WHERE id = %(id)s", {"id": j1})
        assert worker.run_once(job_types=("custom_test",)) is True

        row2 = db_execute(test_db_url, "SELECT status::text AS status, attempts, finished_at FROM jobs WHERE id = %(id)s", {"id": j1})[0]
        assert row2["status"] == "failed"
        assert row2["attempts"] == 2
        assert row2["finished_at"] is not None
        assert worker.run_once(job_types=("custom_test",)) is False
    finally:
        db.close()


def test_post_safety_none_publishes_records_ai_results_and_enqueues_embed(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    app = create_app(
        make_settings(SAFETY_DEV_STUB=False, SAFETY_INLINE_WORKER=True),
        email_sender=email_sender,
        llm_client=StubLLMClient(_json_resp(risk_level="none", confidence="high")),
        safety_model_name="test-safety-model",
    )
    expected_prompt_ver = prompt_version(load_system_prompt())

    with TestClient(app) as tc:
        _, csrf = register_user(tc, email_sender, email="safe_none@example.com", nickname="safe_none", verify=True)
        resp = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Đêm nay trời mưa nhẹ, mình thấy hơi nhớ nhà.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["status"] == "published"
        assert body["published_at"] is not None
        assert body["support"] is None
        post_id = body["id"]

    # ai_results persisted with exact prompt_version, parse_ok=True, risk_level='none'.
    ai_rows = db_execute(
        test_db_url,
        "SELECT model_name, prompt_version, risk_level::text AS risk_level, parse_ok, latency_ms FROM ai_results WHERE target_post_id = %(pid)s",
        {"pid": post_id},
    )
    assert len(ai_rows) == 1
    assert ai_rows[0]["model_name"] == "test-safety-model"
    assert ai_rows[0]["prompt_version"] == expected_prompt_ver
    assert ai_rows[0]["risk_level"] == "none"
    assert ai_rows[0]["parse_ok"] is True
    assert ai_rows[0]["latency_ms"] >= 0

    # safety_check job is done AND embed_post job was queued.
    job_rows = {
        r["type"]: r["status"]
        for r in db_execute(test_db_url, "SELECT type, status::text AS status FROM jobs")
    }
    assert job_rows[JOB_SAFETY_CHECK] == "done"
    assert job_rows[JOB_EMBED_POST] == "queued"

    # No moderation_cases created for safe posts.
    assert db_execute(test_db_url, "SELECT id FROM moderation_cases") == []


def test_post_safety_hard_rule_floor_and_review_with_support(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
    tmp_path: Path,
):
    support_file = tmp_path / "support.json"
    support_file.write_text(
        json.dumps({"items": [{"name": "Support Line", "description": "Help", "contact": "contact-placeholder"}]}),
        encoding="utf-8",
    )
    # LLM erroneously says 'none', but hard rule detects phone number -> must upgrade to in_review!
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=True,
            SUPPORT_RESOURCES_PATH=str(support_file),
        ),
        email_sender=email_sender,
        llm_client=StubLLMClient(_json_resp(risk_level="none", confidence="high")),
        safety_model_name="test-safety-model",
    )
    with TestClient(app) as tc:
        _, csrf = register_user(tc, email_sender, email="hardrule@example.com", nickname="hardrule", verify=True)
        resp = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Gọi cho mình số 0912345678 nhé.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["status"] == "in_review"
        assert body["published_at"] is None
        post_id = body["id"]

    cases = db_execute(
        test_db_url,
        "SELECT source::text AS source, priority, status::text AS status FROM moderation_cases WHERE target_post_id = %(pid)s",
        {"pid": post_id},
    )
    assert len(cases) == 1
    assert cases[0]["source"] == "ai_flag"
    assert cases[0]["priority"] == 2

    # Never enqueues embed_post for in_review posts.
    embed_jobs = db_execute(test_db_url, "SELECT id FROM jobs WHERE type = %(t)s", {"t": JOB_EMBED_POST})
    assert embed_jobs == []


def test_post_safety_crisis_returns_support_payload_and_hides_from_others(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
    tmp_path: Path,
):
    support_file = tmp_path / "support.json"
    support_file.write_text(
        json.dumps(
            {
                "items": [
                    {
                        "name": "Configured Crisis Resource",
                        "description": "Confidential support",
                        "contact": "configured-contact",
                        "hours": "24/7",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=True,
            SUPPORT_RESOURCES_PATH=str(support_file),
        ),
        email_sender=email_sender,
        llm_client=StubLLMClient(
            _json_resp(
                risk_level="crisis",
                categories=["self_harm_imminent"],
                support_recommended=True,
                confidence="high",
                reason="Imminent risk",
            )
        ),
        safety_model_name="test-safety-model",
    )
    with TestClient(app) as tc_a, TestClient(app) as tc_b:
        user_a, csrf_a = register_user(tc_a, email_sender, email="crisis_a@example.com", nickname="crisis_a", verify=True)
        user_b, _ = register_user(tc_b, email_sender, email="crisis_b@example.com", nickname="crisis_b", verify=True)

        resp = tc_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Mình viết lời từ biệt tối nay.", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["status"] == "crisis"
        assert body["published_at"] is None
        assert body["support"]["items"] == [
            {
                "name": "Configured Crisis Resource",
                "description": "Confidential support",
                "contact": "configured-contact",
                "hours": "24/7",
            }
        ]
        assert isinstance(body["support"]["message"], str) and body["support"]["message"]
        post_id = body["id"]

        # Owner GET /posts/{id} also includes support payload; another user gets 404 NOT_FOUND.
        owner_get = tc_a.get(f"/api/v1/posts/{post_id}")
        assert owner_get.status_code == 200
        assert owner_get.json()["support"] == body["support"]
        assert tc_b.get(f"/api/v1/posts/{post_id}").status_code == 404

    cases = db_execute(
        test_db_url,
        "SELECT priority FROM moderation_cases WHERE target_post_id = %(pid)s",
        {"pid": post_id},
    )
    assert len(cases) == 1
    assert cases[0]["priority"] == 3
    assert db_execute(test_db_url, "SELECT id FROM jobs WHERE type = %(t)s", {"t": JOB_EMBED_POST}) == []


def test_post_safety_fail_safe_on_llm_error_and_bad_json(
    make_settings,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    for bad_client in (StubLLMClient(TimeoutError("LLM timed out")), StubLLMClient("not valid json {")):
        app = create_app(
            make_settings(SAFETY_DEV_STUB=False, SAFETY_INLINE_WORKER=True),
            email_sender=email_sender,
            llm_client=bad_client,
            safety_model_name="test-safety-model",
        )
        with TestClient(app) as tc:
            tag = "err" if isinstance(bad_client._response, Exception) else "badjson"
            _, csrf = register_user(tc, email_sender, email=f"fs_{tag}@example.com", nickname=f"fs_{tag}", verify=True)
            resp = tc.post(
                "/api/v1/posts",
                json={"type": "story", "content": "Một ngày bình thường.", "is_anonymous": True},
                headers={"X-CSRF-Token": csrf},
            )
            assert resp.status_code == 201
            body = resp.json()
            assert body["status"] == "in_review"
            assert body["published_at"] is None

            ai_row = db_execute(
                test_db_url,
                "SELECT risk_level::text AS risk_level, parse_ok FROM ai_results WHERE target_post_id = %(pid)s",
                {"pid": body["id"]},
            )[0]
            assert ai_row["risk_level"] == "review"
            assert ai_row["parse_ok"] is False


def test_post_safety_returns_202_when_exceeding_wait_window_then_worker_completes(
    make_settings,
    email_sender: CaptureEmailSender,
):
    app = create_app(
        make_settings(
            SAFETY_DEV_STUB=False,
            SAFETY_INLINE_WORKER=False,
            SAFETY_SYNC_WAIT_SECONDS=0.05,
        ),
        email_sender=email_sender,
        llm_client=StubLLMClient(_json_resp(risk_level="none", confidence="high")),
        safety_model_name="test-safety-model",
    )
    with TestClient(app) as tc:
        _, csrf = register_user(tc, email_sender, email="async_post@example.com", nickname="async_post", verify=True)
        resp = tc.post(
            "/api/v1/posts",
            json={"type": "story", "content": "Async story", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf},
        )
        assert resp.status_code == 202
        body = resp.json()
        assert body["status"] == "pending"
        assert body["published_at"] is None
        post_id = body["id"]

        # Background worker picks up safety_check job and publishes the post.
        assert app.state.worker.run_once(job_types=(JOB_SAFETY_CHECK,)) is True

        polled = tc.get(f"/api/v1/posts/{post_id}")
        assert polled.status_code == 200
        assert polled.json()["status"] == "published"
        assert polled.json()["published_at"] is not None


def test_letter_messages_must_pass_safety_before_scheduled(
    make_client,
    email_sender: CaptureEmailSender,
    test_db_url: str,
):
    c_a = make_client()
    user_a, csrf_a = register_user(c_a, email_sender, email="msg_a@example.com", nickname="msg_a", verify=True)
    c_b = make_client()
    user_b, _ = register_user(c_b, email_sender, email="msg_b@example.com", nickname="msg_b", verify=True)

    # Create 3 posts so each scenario gets its own thread (unique post_id, initiator_id).
    posts = [
        c_a.post(
            "/api/v1/posts",
            json={"type": "story", "content": f"Story {i}", "is_anonymous": True},
            headers={"X-CSRF-Token": csrf_a},
        ).json()
        for i in range(3)
    ]

    db = Database(test_db_url)
    db.open()
    try:
        scenarios = [
            ("none", _json_resp(risk_level="none", confidence="high"), "scheduled", 0),
            ("fail_safe", RuntimeError("timeout"), "in_review", 1),
            (
                "crisis",
                _json_resp(
                    risk_level="crisis",
                    categories=["self_harm_imminent"],
                    support_recommended=True,
                    confidence="high",
                    reason="Crisis letter",
                ),
                "rejected",
                1,
            ),
        ]
        for idx, (label, llm_out, expected_status, expected_cases) in enumerate(scenarios):
            _, mid = insert_thread_and_message(
                test_db_url,
                post_id=posts[idx]["id"],
                initiator_id=user_b["id"],
                author_id=user_a["id"],
                thread_status="pending",
                msg_status="pending",
                seq=1,
                content=f"Letter content for {label}",
            )
            with db.connection() as conn:
                with conn.cursor() as cur:
                    enqueue_message_safety_job(cur, mid)
                conn.commit()

            safety = SafetyService(llm_client=StubLLMClient(llm_out), model_name="test-msg-model")
            worker = JobWorker(db, safety, worker_id=f"msg-worker-{label}")
            assert worker.run_once(job_types=(JOB_SAFETY_CHECK,)) is True

            m_row = db_execute(
                test_db_url,
                "SELECT status::text AS status, risk_level::text AS risk_level FROM letter_messages WHERE id = %(id)s",
                {"id": mid},
            )[0]
            assert m_row["status"] == expected_status

            ai_rows = db_execute(
                test_db_url,
                "SELECT parse_ok, prompt_version FROM ai_results WHERE target_message_id = %(id)s",
                {"id": mid},
            )
            assert len(ai_rows) == 1
            assert ai_rows[0]["parse_ok"] is (label != "fail_safe")

            case_rows = db_execute(
                test_db_url,
                "SELECT priority FROM moderation_cases WHERE target_message_id = %(id)s",
                {"id": mid},
            )
            assert len(case_rows) == expected_cases
            if label == "crisis":
                assert case_rows[0]["priority"] == 3
    finally:
        db.close()

