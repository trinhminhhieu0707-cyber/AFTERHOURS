"""Content and thread state machine policy guards (database/001_init.sql Appendix A)."""
from __future__ import annotations

POST_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"published", "in_review", "rejected", "crisis"}),
    "in_review": frozenset({"published", "rejected", "removed"}),
    "published": frozenset({"removed"}),
    "crisis": frozenset({"in_review", "removed"}),
    "rejected": frozenset(),
    "removed": frozenset(),
}

THREAD_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"active", "declined", "blocked", "closed"}),
    "active": frozenset({"closed", "blocked"}),
    "declined": frozenset(),
    "closed": frozenset(),
    "blocked": frozenset(),
}

MESSAGE_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"scheduled", "in_review", "rejected", "cancelled"}),
    "in_review": frozenset({"scheduled", "rejected", "cancelled"}),
    "scheduled": frozenset({"delivered", "cancelled"}),
    "delivered": frozenset(),
    "rejected": frozenset(),
    "cancelled": frozenset(),
}


class InvalidStateTransitionError(ValueError):
    """Raised when a service attempts a state transition forbidden by the schema spec."""


def _validate(entity: str, table: dict[str, frozenset[str]], current: str, target: str) -> None:
    allowed = table.get(current)
    if allowed is None or target not in allowed:
        raise InvalidStateTransitionError(
            f"Forbidden {entity} state transition: {current!r} -> {target!r}"
        )


def validate_post_transition(current: str, target: str) -> None:
    _validate("post", POST_TRANSITIONS, current, target)


def validate_thread_transition(current: str, target: str) -> None:
    _validate("thread", THREAD_TRANSITIONS, current, target)


def validate_message_transition(current: str, target: str) -> None:
    _validate("message", MESSAGE_TRANSITIONS, current, target)

