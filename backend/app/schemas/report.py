"""Report schemas (docs/api_spec.md section 9 and database/001_init.sql enums)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, Field


class ReportTargetType(str, Enum):
    post = "post"
    message = "message"
    user = "user"


class ReportReason(str, Enum):
    spam = "spam"
    harassment = "harassment"
    hate = "hate"
    self_harm = "self_harm"
    sexual_content = "sexual_content"
    minor_safety = "minor_safety"
    underage_user = "underage_user"
    privacy_leak = "privacy_leak"
    other = "other"


class ReportStatus(str, Enum):
    open = "open"
    reviewing = "reviewing"
    actioned = "actioned"
    dismissed = "dismissed"


class CreateReportRequest(BaseModel):
    target_type: ReportTargetType
    target_id: UUID
    reason: ReportReason
    detail: str | None = Field(default=None, max_length=1000)


class ReportCreatedResponse(BaseModel):
    id: UUID


class ReportMineItem(BaseModel):
    id: UUID
    status: ReportStatus
    created_at: datetime


class ReportMineListResponse(BaseModel):
    items: list[ReportMineItem]
    next_cursor: str | None = None

