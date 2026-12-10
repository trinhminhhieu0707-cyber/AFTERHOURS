"""Moderation schemas (docs/api_spec.md section 'Kiểm duyệt (/moderation)')."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.auth import UserStatus


class CaseSource(str, Enum):
    user_report = "user_report"
    ai_flag = "ai_flag"
    system = "system"


class CaseStatus(str, Enum):
    open = "open"
    in_progress = "in_progress"
    resolved = "resolved"
    escalated = "escalated"


class CaseResolution(str, Enum):
    approved = "approved"
    rejected = "rejected"
    removed = "removed"
    sanctioned = "sanctioned"
    dismissed = "dismissed"


class SanctionType(str, Enum):
    warning = "warning"
    suspension = "suspension"
    ban = "ban"


class ModerationCaseItem(BaseModel):
    id: UUID
    source: CaseSource
    status: CaseStatus
    priority: int
    target_type: Literal["post", "message", "user"]
    target_id: UUID
    assigned_to: UUID | None = None
    resolution: CaseResolution | None = None
    resolution_note: str | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None


class ModerationCaseListResponse(BaseModel):
    items: list[ModerationCaseItem]
    next_cursor: str | None = None


class ModerationTargetPost(BaseModel):
    kind: Literal["post"] = "post"
    id: UUID
    type: str
    content: str
    status: str
    risk_level: str | None = None
    is_anonymous: bool
    created_at: datetime
    published_at: datetime | None = None


class ModerationTargetMessage(BaseModel):
    kind: Literal["message"] = "message"
    id: UUID
    thread_id: UUID
    seq: int
    content: str
    status: str
    risk_level: str | None = None
    created_at: datetime
    deliver_at: datetime


class ModerationTargetUser(BaseModel):
    kind: Literal["user"] = "user"
    status: UserStatus
    created_at: datetime


ModerationTarget = ModerationTargetPost | ModerationTargetMessage | ModerationTargetUser


class ModerationAIResultItem(BaseModel):
    id: UUID
    task_type: str
    model_name: str
    prompt_version: str
    risk_level: str | None = None
    result_json: dict[str, Any]
    parse_ok: bool
    latency_ms: int | None = None
    created_at: datetime


class ModerationReportItem(BaseModel):
    id: UUID
    reason: str
    detail: str | None = None
    status: str
    created_at: datetime


class ModerationAuthorRef(BaseModel):
    """Pseudonymous internal author reference (no email, nickname, or raw user_id)."""

    ref: str
    prior_sanctions_count: int
    account_status: UserStatus


class ModerationCaseDetailResponse(BaseModel):
    case: ModerationCaseItem
    target: ModerationTarget | None = None
    ai: list[ModerationAIResultItem]
    reports: list[ModerationReportItem]
    author_ref: ModerationAuthorRef | None = None


class ClaimCaseResponse(BaseModel):
    assigned_to: UUID


class SanctionInput(BaseModel):
    type: SanctionType
    reason: str = Field(min_length=1, max_length=500)
    ends_at: datetime | None = None


class ResolveCaseRequest(BaseModel):
    resolution: CaseResolution
    note: str = Field(min_length=1, max_length=1000)
    sanction: SanctionInput | None = None


class EscalateCaseRequest(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class EscalateCaseResponse(BaseModel):
    status: CaseStatus

