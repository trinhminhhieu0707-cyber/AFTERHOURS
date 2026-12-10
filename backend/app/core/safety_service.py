"""Safety integration service wrapping backend/app/ai/safety/safety_agent.py.

Integrates the existing 3-layer Safety Agent without rewriting it:
- Any LLM error, timeout, or invalid JSON -> fail-safe 'review' (never defaults to 'none'/'published').
- Hard rules only raise risk level, never lower.
- Persists `ai_results` with prompt_version, parse_ok, risk_level, latency_ms, result_json.
- Enforces state machine transitions and creates moderation_cases for review/crisis items.
- Enqueues `embed_post` job when a post transitions to `published`.
- Routes letter messages through Safety before entering `scheduled`.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from app.ai.safety.safety_agent import (
    AnthropicClient,
    LLMClient,
    RuleHit,
    SafetyDecision,
    assess,
    load_system_prompt,
    message_status_for,
    moderation_priority,
    post_status_for,
    prompt_version,
    scan_rules,
)
from app.core.jobs import JOB_EMBED_POST, JOB_SAFETY_CHECK, enqueue_job
from app.core.state_machine import validate_message_transition, validate_post_transition
from app.db.pool import Database


class FailSafeUnconfiguredLLMClient:
    """Used when SAFETY_MODEL is not configured; triggers Safety Agent fail-safe ('review')."""

    def complete(self, system: str, user: str) -> str:
        raise RuntimeError("SAFETY_MODEL is not configured")


class DevStubSafeLLMClient:
    """Dev-only stub LLM returning 'none' so the full 3-layer Safety pipeline can be exercised offline.

    Hard rules (scan_rules) and policy (decide) still run identically — never bypasses safety rules.
    """

    def complete(self, system: str, user: str) -> str:
        return json.dumps(
            {
                "risk_level": "none",
                "categories": [],
                "support_recommended": False,
                "confidence": "high",
                "reason": "dev stub",
            }
        )


def build_default_llm_client(
    safety_model: str,
    *,
    safety_dev_stub: bool = False,
    app_env: str = "development",
    timeout: float = 4.0,
) -> tuple[LLMClient, str]:
    """Instantiate LLM client strictly from env vars; refuse SAFETY_DEV_STUB in production."""
    if safety_dev_stub:
        if app_env == "production":
            raise RuntimeError("SAFETY_DEV_STUB must NEVER be enabled when APP_ENV=production.")
        return DevStubSafeLLMClient(), "dev-stub"

    model = safety_model.strip()
    if not model:
        return FailSafeUnconfiguredLLMClient(), "unconfigured"
    try:
        return AnthropicClient(model=model, timeout=timeout), model
    except Exception:
        return FailSafeUnconfiguredLLMClient(), model


@dataclass(frozen=True)
class SafetyOutcome:
    target_id: UUID
    new_status: str
    decision: SafetyDecision
    latency_ms: int


def enqueue_post_safety_job(cur, post_id: UUID) -> UUID | None:
    return enqueue_job(
        cur,
        job_type=JOB_SAFETY_CHECK,
        payload={"target_type": "post", "target_id": str(post_id)},
        idempotency_key=f"safety_check:post:{post_id}",
    )


def enqueue_message_safety_job(cur, message_id: UUID) -> UUID | None:
    return enqueue_job(
        cur,
        job_type=JOB_SAFETY_CHECK,
        payload={"target_type": "message", "target_id": str(message_id)},
        idempotency_key=f"safety_check:message:{message_id}",
    )


RULES_ONLY_MODEL_NAME = "rules-only"
RULES_ONLY_PROMPT_VERSION = "rules-only"


def manual_review_priority(hits: list[RuleHit]) -> tuple[int, bool]:
    """Compute (moderation_case priority, support_recommended) strictly from hard rules.

    - Priority 3 + support_recommended=True when self-harm phrases match.
    - Priority 2 when personal_info or spam_scam rules match.
    - Priority 1 otherwise.
    """
    if any(h.support or h.category in ("self_harm_other", "self_harm_imminent") for h in hits):
        return 3, True
    if any(h.category in ("personal_info", "spam_scam") for h in hits):
        return 2, False
    return 1, False


def _manual_review_decision_and_json(hits: list[RuleHit]) -> tuple[SafetyDecision, dict, int]:
    priority, support_recommended = manual_review_priority(hits)
    categories = list(dict.fromkeys(h.category for h in hits))
    rule_hits = [h.rule for h in hits]
    flags = ["manual_review"] + [f"floor:{h.rule}" for h in hits]
    decision = SafetyDecision(
        level="review",
        categories=categories,
        support_recommended=support_recommended,
        confidence="high",
        reason="Manual review mode (rules-only).",
        parse_ok=True,
        llm_level=None,
        rule_hits=rule_hits,
        flags=flags,
    )
    # Never include user content in ai_results.result_json.
    result_json = {
        "mode": "manual_review",
        "level": "review",
        "categories": categories,
        "support_recommended": support_recommended,
        "rule_hits": rule_hits,
        "flags": flags,
    }
    return decision, result_json, priority


class SafetyService:
    """Orchestrates Safety Agent evaluation, DB persistence, and state transitions."""

    def __init__(
        self,
        *,
        llm_client: LLMClient,
        model_name: str,
        system_prompt: str | None = None,
        safety_mode: Literal["manual_review", "auto"] = "auto",
    ) -> None:
        self.llm_client = llm_client
        self.model_name = model_name or "unconfigured"
        self.system_prompt = system_prompt if system_prompt is not None else load_system_prompt()
        self.prompt_ver = prompt_version(self.system_prompt)
        self.safety_mode: Literal["manual_review", "auto"] = safety_mode

    def apply_manual_review_post(self, cur, *, post_id: UUID, content: str) -> SafetyOutcome:
        """Rules-only synchronous manual_review transition for a newly inserted pending post."""
        t0 = time.perf_counter()
        hits = scan_rules(content)
        decision, result_json, priority = _manual_review_decision_and_json(hits)
        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))

        validate_post_transition("pending", "in_review")

        cur.execute(
            """
            INSERT INTO ai_results (
                task_type, target_post_id, model_name, prompt_version,
                risk_level, result_json, parse_ok, latency_ms
            )
            VALUES (
                'safety', %(post_id)s, %(model_name)s, %(prompt_version)s,
                'review'::risk_level, %(result_json)s, true, %(latency_ms)s
            )
            """,
            {
                "post_id": post_id,
                "model_name": RULES_ONLY_MODEL_NAME,
                "prompt_version": RULES_ONLY_PROMPT_VERSION,
                "result_json": Jsonb(result_json),
                "latency_ms": latency_ms,
            },
        )
        cur.execute(
            """
            UPDATE posts
            SET status = 'in_review'::post_status,
                risk_level = 'review'::risk_level
            WHERE id = %(post_id)s
            """,
            {"post_id": post_id},
        )
        cur.execute(
            """
            INSERT INTO moderation_cases (source, target_post_id, priority)
            VALUES ('system', %(post_id)s, %(priority)s)
            """,
            {"post_id": post_id, "priority": priority},
        )
        return SafetyOutcome(
            target_id=post_id,
            new_status="in_review",
            decision=decision,
            latency_ms=latency_ms,
        )

    def apply_manual_review_message(self, cur, *, message_id: UUID, content: str) -> SafetyOutcome:
        """Rules-only synchronous manual_review transition for a newly inserted pending letter."""
        t0 = time.perf_counter()
        hits = scan_rules(content)
        decision, result_json, priority = _manual_review_decision_and_json(hits)
        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))

        validate_message_transition("pending", "in_review")

        cur.execute(
            """
            INSERT INTO ai_results (
                task_type, target_message_id, model_name, prompt_version,
                risk_level, result_json, parse_ok, latency_ms
            )
            VALUES (
                'safety', %(message_id)s, %(model_name)s, %(prompt_version)s,
                'review'::risk_level, %(result_json)s, true, %(latency_ms)s
            )
            """,
            {
                "message_id": message_id,
                "model_name": RULES_ONLY_MODEL_NAME,
                "prompt_version": RULES_ONLY_PROMPT_VERSION,
                "result_json": Jsonb(result_json),
                "latency_ms": latency_ms,
            },
        )
        cur.execute(
            """
            UPDATE letter_messages
            SET status = 'in_review'::message_status,
                risk_level = 'review'::risk_level
            WHERE id = %(message_id)s
            """,
            {"message_id": message_id},
        )
        cur.execute(
            """
            INSERT INTO moderation_cases (source, target_message_id, priority)
            VALUES ('system', %(message_id)s, %(priority)s)
            """,
            {"message_id": message_id, "priority": priority},
        )
        return SafetyOutcome(
            target_id=message_id,
            new_status="in_review",
            decision=decision,
            latency_ms=latency_ms,
        )

    def process_post(self, db: Database, post_id: UUID) -> SafetyOutcome | None:
        """Evaluate a `pending` post via Safety Agent (or rules-only in manual_review)."""
        if self.safety_mode == "manual_review":
            with db.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT content, status::text AS status FROM posts WHERE id = %(post_id)s FOR UPDATE",
                        {"post_id": post_id},
                    )
                    locked = cur.fetchone()
                    if locked is None or locked["status"] != "pending":
                        return None
                    outcome = self.apply_manual_review_post(
                        cur, post_id=post_id, content=locked["content"]
                    )
                conn.commit()
            return outcome

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, type::text AS type, content, status::text AS status
                    FROM posts
                    WHERE id = %(post_id)s
                    """,
                    {"post_id": post_id},
                )
                row = cur.fetchone()
        if row is None or row["status"] != "pending":
            return None

        t0 = time.perf_counter()
        decision = assess(
            row["content"],
            row["type"],
            self.llm_client,
            system_prompt=self.system_prompt,
        )
        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        target_status = post_status_for(decision.level)

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status::text AS status FROM posts WHERE id = %(post_id)s FOR UPDATE",
                    {"post_id": post_id},
                )
                locked = cur.fetchone()
                if locked is None or locked["status"] != "pending":
                    return None

                validate_post_transition(locked["status"], target_status)

                cur.execute(
                    """
                    INSERT INTO ai_results (
                        task_type, target_post_id, model_name, prompt_version,
                        risk_level, result_json, parse_ok, latency_ms
                    )
                    VALUES (
                        'safety', %(post_id)s, %(model_name)s, %(prompt_version)s,
                        %(risk_level)s::risk_level, %(result_json)s, %(parse_ok)s, %(latency_ms)s
                    )
                    """,
                    {
                        "post_id": post_id,
                        "model_name": self.model_name,
                        "prompt_version": self.prompt_ver,
                        "risk_level": decision.level,
                        "result_json": Jsonb(decision.to_result_json()),
                        "parse_ok": decision.parse_ok,
                        "latency_ms": latency_ms,
                    },
                )

                if target_status == "published":
                    cur.execute(
                        """
                        UPDATE posts
                        SET status = 'published',
                            risk_level = %(risk_level)s::risk_level,
                            published_at = COALESCE(published_at, now())
                        WHERE id = %(post_id)s
                        """,
                        {"post_id": post_id, "risk_level": decision.level},
                    )
                    enqueue_job(
                        cur,
                        job_type=JOB_EMBED_POST,
                        payload={"post_id": str(post_id)},
                        idempotency_key=f"embed_post:{post_id}",
                    )
                else:
                    cur.execute(
                        """
                        UPDATE posts
                        SET status = %(status)s::post_status,
                            risk_level = %(risk_level)s::risk_level
                        WHERE id = %(post_id)s
                        """,
                        {
                            "post_id": post_id,
                            "status": target_status,
                            "risk_level": decision.level,
                        },
                    )
                    priority = moderation_priority(decision)
                    if priority > 0:
                        cur.execute(
                            """
                            INSERT INTO moderation_cases (source, target_post_id, priority)
                            VALUES ('ai_flag', %(post_id)s, %(priority)s)
                            """,
                            {"post_id": post_id, "priority": priority},
                        )
            conn.commit()

        return SafetyOutcome(
            target_id=post_id,
            new_status=target_status,
            decision=decision,
            latency_ms=latency_ms,
        )

    def process_message(self, db: Database, message_id: UUID) -> SafetyOutcome | None:
        """Evaluate a `pending` letter_message via Safety Agent (or rules-only in manual_review)."""
        if self.safety_mode == "manual_review":
            with db.connection() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT content, status::text AS status FROM letter_messages WHERE id = %(message_id)s FOR UPDATE",
                        {"message_id": message_id},
                    )
                    locked = cur.fetchone()
                    if locked is None or locked["status"] != "pending":
                        return None
                    outcome = self.apply_manual_review_message(
                        cur, message_id=message_id, content=locked["content"]
                    )
                conn.commit()
            return outcome

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, seq, content, status::text AS status
                    FROM letter_messages
                    WHERE id = %(message_id)s
                    """,
                    {"message_id": message_id},
                )
                row = cur.fetchone()
        if row is None or row["status"] != "pending":
            return None

        kind = "letter" if int(row["seq"]) == 1 else "reply"
        t0 = time.perf_counter()
        decision = assess(
            row["content"],
            kind,
            self.llm_client,
            system_prompt=self.system_prompt,
        )
        latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
        target_status = message_status_for(decision.level)

        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status::text AS status FROM letter_messages WHERE id = %(message_id)s FOR UPDATE",
                    {"message_id": message_id},
                )
                locked = cur.fetchone()
                if locked is None or locked["status"] != "pending":
                    return None

                validate_message_transition(locked["status"], target_status)

                cur.execute(
                    """
                    INSERT INTO ai_results (
                        task_type, target_message_id, model_name, prompt_version,
                        risk_level, result_json, parse_ok, latency_ms
                    )
                    VALUES (
                        'safety', %(message_id)s, %(model_name)s, %(prompt_version)s,
                        %(risk_level)s::risk_level, %(result_json)s, %(parse_ok)s, %(latency_ms)s
                    )
                    """,
                    {
                        "message_id": message_id,
                        "model_name": self.model_name,
                        "prompt_version": self.prompt_ver,
                        "risk_level": decision.level,
                        "result_json": Jsonb(decision.to_result_json()),
                        "parse_ok": decision.parse_ok,
                        "latency_ms": latency_ms,
                    },
                )

                cur.execute(
                    """
                    UPDATE letter_messages
                    SET status = %(status)s::message_status,
                        risk_level = %(risk_level)s::risk_level
                    WHERE id = %(message_id)s
                    """,
                    {
                        "message_id": message_id,
                        "status": target_status,
                        "risk_level": decision.level,
                    },
                )

                if target_status in ("in_review", "rejected"):
                    priority = moderation_priority(decision)
                    if priority > 0:
                        cur.execute(
                            """
                            INSERT INTO moderation_cases (source, target_message_id, priority)
                            VALUES ('ai_flag', %(message_id)s, %(priority)s)
                            """,
                            {"message_id": message_id, "priority": priority},
                        )
            conn.commit()

        return SafetyOutcome(
            target_id=message_id,
            new_status=target_status,
            decision=decision,
            latency_ms=latency_ms,
        )

