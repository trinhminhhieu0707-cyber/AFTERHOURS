"""Loader for crisis support resources from config/support_resources.json.

Never fabricates phone numbers or support contacts: returns a warm, general message
(with zero phone numbers) and an empty items list if unconfigured.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.schemas.profile import SupportResourceItem, SupportResourcesResponse

DEFAULT_SUPPORT_MESSAGE = (
    "Nếu lúc này bạn đang thấy quá nặng nề hoặc không an toàn, bạn không cần phải chịu đựng một mình. "
    "Hãy liên hệ với người thân, bạn bè đáng tin cậy hoặc dịch vụ hỗ trợ khẩn cấp tại nơi bạn sinh sống "
    "để nhận được sự lắng nghe và giúp đỡ kịp thời."
)


def load_support_payload(path: Path) -> SupportResourcesResponse:
    if not path.exists():
        return SupportResourcesResponse(message=DEFAULT_SUPPORT_MESSAGE, items=[])
    raw_text = path.read_text(encoding="utf-8").strip()
    if not raw_text:
        return SupportResourcesResponse(message=DEFAULT_SUPPORT_MESSAGE, items=[])
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        return SupportResourcesResponse(message=DEFAULT_SUPPORT_MESSAGE, items=[])

    raw_msg = data.get("message")
    message = raw_msg.strip() if isinstance(raw_msg, str) and raw_msg.strip() else DEFAULT_SUPPORT_MESSAGE

    raw_items = data.get("items", [])
    items = (
        [SupportResourceItem.model_validate(item) for item in raw_items]
        if isinstance(raw_items, list)
        else []
    )
    return SupportResourcesResponse(message=message, items=items)


def load_support_resources(path: Path) -> list[SupportResourceItem]:
    return load_support_payload(path).items
