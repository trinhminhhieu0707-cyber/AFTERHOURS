"""Pydantic schemas for AFTERHOURS Night Post Office flagship features:

1. Soft Curfew Night Gate, anonymous lit windows, warm glow, & shareable Night Ticket.
2. Unsent Letters Exchange ("Bưu Điện Thư Thất Lạc").
3. 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối") async simultaneous reveal.
"""
from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.schemas.post import PostPublicResponse, UnsentRecipientTag
from app.schemas.profile import SupportResourcesResponse


class NightMood(str, Enum):
    sleepless = "sleepless"
    adrift = "adrift"
    overwhelmed = "overwhelmed"
    nostalgic = "nostalgic"
    quiet_hope = "quiet_hope"
    need_listener = "need_listener"


class NightMoodOption(BaseModel):
    key: NightMood
    label: str
    short_desc: str


class NightStatusResponse(BaseModel):
    night_gate_enabled: bool
    is_night_open: bool
    soft_curfew_active: bool
    open_hour: int
    close_hour: int
    local_time_label: str
    night_date: date
    seconds_until_change: int
    next_open_at: datetime | None = None
    next_close_at: datetime | None = None
    soft_curfew_message: str
    awake_label: str
    window_lights: list[NightMood] = Field(default_factory=list)
    my_mood: NightMood | None = None
    my_warmth_received: int = 0
    my_total_nights: int = 0
    mood_options: list[NightMoodOption] = Field(default_factory=list)


class NightCheckinRequest(BaseModel):
    mood: NightMood


class NightGlowResponse(BaseModel):
    sent: bool
    message: str


class NightTicketResponse(BaseModel):
    """Privacy-safe Night Ticket payload for local Canvas PNG rendering (zero PII / zero content)."""

    ticket_no: str
    night_date: date
    checked_in_time: str
    night_count: int
    mood_key: NightMood | None = None
    mood_label: str
    summary_lines: list[str]
    closing_quote: str


# ------------------------------------------------------------------
# Unsent Letters Exchange ("Bưu Điện Thư Thất Lạc")
# ------------------------------------------------------------------
class UnsentRecipientOption(BaseModel):
    key: UnsentRecipientTag
    label: str
    placeholder: str


class UnsentTodayResponse(BaseModel):
    night_date: date
    picked_today_count: int
    limit_per_night: int
    remaining_today: int
    recipient_options: list[UnsentRecipientOption] = Field(default_factory=list)
    items: list[PostPublicResponse] = Field(default_factory=list)


class PickUnsentRequest(BaseModel):
    recipient_tag: UnsentRecipientTag | None = None


class PickUnsentResponse(BaseModel):
    night_date: date
    status: Literal["picked", "limit_reached", "empty_post_office"]
    remaining_today: int
    limit_per_night: int
    post: PostPublicResponse | None = None


# ------------------------------------------------------------------
# 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối")
# ------------------------------------------------------------------
class BlindDoorStatus(str, Enum):
    waiting_match = "waiting_match"
    active = "active"
    completed = "completed"
    converted = "converted"
    closed = "closed"
    blocked = "blocked"
    expired = "expired"


class DoorRoundView(BaseModel):
    """Strictly hides partner_answer until BOTH participants have submitted this round."""

    round_no: int
    title: str
    question: str
    hint: str
    my_answer: str | None = None
    partner_submitted: bool = False
    unlocked: bool = False
    partner_answer: str | None = None


class EnterDoorRequest(BaseModel):
    mood_tag: NightMood
    round_1_answer: str = Field(min_length=1, max_length=1500)

    @field_validator("round_1_answer")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("round_1_answer must not be blank")
        return v.strip()


class SubmitDoorAnswerRequest(BaseModel):
    round_no: int = Field(ge=2, le=3)
    content: str = Field(min_length=1, max_length=1500)

    @field_validator("content")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("content must not be blank")
        return v.strip()


class DoorSessionSummary(BaseModel):
    id: UUID
    mood_tag: NightMood
    mood_label: str
    journey_title: str
    status: BlindDoorStatus
    current_round: int
    needs_my_turn: bool
    partner_waiting_on_me: bool
    converted_thread_id: UUID | None = None
    updated_at: datetime


class DoorLobbyJourneyPreview(BaseModel):
    mood_tag: NightMood
    mood_label: str
    short_desc: str
    journey_title: str
    door_1_question: str
    door_1_hint: str
    has_waiting_stranger: bool = False


class DoorListResponse(BaseModel):
    waiting_moods: list[NightMood] = Field(default_factory=list)
    active_count: int = 0
    action_needed_count: int = 0
    journeys: list[DoorLobbyJourneyPreview] = Field(default_factory=list)
    sessions: list[DoorSessionSummary] = Field(default_factory=list)


class DoorSessionDetailResponse(BaseModel):
    id: UUID
    mood_tag: NightMood
    mood_label: str
    journey_title: str
    status: BlindDoorStatus
    current_round: int
    rounds: list[DoorRoundView]
    can_continue_to_letters: bool = False
    my_want_continue: bool = False
    partner_want_continue: bool = False
    converted_thread_id: UUID | None = None
    queued_for_night: bool = False
    created_at: datetime
    updated_at: datetime


class EnterDoorResponse(BaseModel):
    outcome: Literal["matched", "waiting_match", "crisis"]
    queued_for_night: bool = False
    session: DoorSessionDetailResponse | None = None
    support: SupportResourcesResponse | None = None


class SubmitDoorAnswerResponse(BaseModel):
    outcome: Literal["submitted_waiting", "round_unlocked", "journey_completed", "crisis"]
    session: DoorSessionDetailResponse | None = None
    support: SupportResourcesResponse | None = None


class ContinueDoorResponse(BaseModel):
    status: BlindDoorStatus
    converted: bool
    my_want_continue: bool
    partner_want_continue: bool
    converted_thread_id: UUID | None = None


class ReportDoorRequest(BaseModel):
    reason: Literal[
        "harassment",
        "hate",
        "sexual_content",
        "privacy_leak",
        "self_harm",
        "spam",
        "other",
    ]
    detail: str | None = Field(default=None, max_length=800)

