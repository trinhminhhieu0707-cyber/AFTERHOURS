"""Curated Vietnamese Nightly Prompts ('Câu hỏi đêm nay').

Deterministically selects one calm, evocative question per night cycle
(using UTC+7 with a 05:00 AM roll-over so writing at 01:00–04:59 AM still
shares the same evening's prompt).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass(frozen=True)
class NightlyPromptDef:
    key: str
    question: str
    hint: str
    topic_slug: str


NIGHTLY_PROMPTS: tuple[NightlyPromptDef, ...] = (
    NightlyPromptDef(
        key="unspoken_tiredness",
        question="Điều gì tuần này khiến bạn mệt mà không tiện kể với những người xung quanh?",
        hint="Có thể chỉ là một gánh nặng rất nhỏ nhưng lặp đi lặp lại mỗi ngày.",
        topic_slug="study-work",
    ),
    NightlyPromptDef(
        key="letter_to_last_year",
        question="Nếu được gửi một câu ngắn cho chính mình của một năm trước, đêm nay bạn muốn nói gì?",
        hint="Một lời an ủi, một lời xin lỗi, hoặc chỉ là báo rằng mình vẫn đang đi tiếp.",
        topic_slug="self-growth",
    ),
    NightlyPromptDef(
        key="quiet_relief",
        question="Gần đây có khoảnh khắc nhỏ nào khiến bạn thấy đỡ cô đơn hơn một chút không?",
        hint="Một tách trà nóng, một tin nhắn bất ngờ, hay một buổi chiều yên ả.",
        topic_slug="loneliness",
    ),
    NightlyPromptDef(
        key="unsent_apology",
        question="Có lời xin lỗi hay lời cảm ơn nào bạn vẫn giữ trong lòng mà chưa từng gửi đi?",
        hint="Viết ra như thể người ấy đang lặng lẽ lắng nghe bạn từ xa.",
        topic_slug="apology",
    ),
    NightlyPromptDef(
        key="pretending_fine",
        question="Hôm nay có lúc nào bạn đã nói «mình ổn» trong khi thật ra không ổn lắm không?",
        hint="Ở đây bạn không cần phải tỏ ra mạnh mẽ hay hợp lý.",
        topic_slug="loneliness",
    ),
    NightlyPromptDef(
        key="letting_go",
        question="Điều gì bạn biết đã đến lúc nên buông nhẹ tay, nhưng vẫn còn chần chừ?",
        hint="Một kỳ vọng cũ, một mối quan hệ đã khép, hay một phiên bản cũ của chính mình.",
        topic_slug="loss",
    ),
    NightlyPromptDef(
        key="family_distance",
        question="Có điều gì bạn muốn người thân hiểu về mình, nhưng mỗi lần định nói lại thôi?",
        hint="Đôi khi khoảng cách lớn nhất lại nằm ngay trong những bữa cơm quen thuộc.",
        topic_slug="family",
    ),
    NightlyPromptDef(
        key="starting_over",
        question="Nếu ngày mai được bắt đầu lại một việc thật nhỏ mà không ai phán xét, bạn sẽ chọn việc gì?",
        hint="Không cần là kế hoạch lớn — chỉ một bước rất khẽ cho riêng bạn.",
        topic_slug="new-beginnings",
    ),
    NightlyPromptDef(
        key="late_night_memory",
        question="Ký ức nào hay bất chợt quay lại với bạn vào những lúc trời đã khuya?",
        hint="Một nơi chốn cũ, một bài hát, hay một buổi tối đã qua rất lâu.",
        topic_slug="love",
    ),
    NightlyPromptDef(
        key="small_gratitude",
        question="Giữa những ngày chật vật gần đây, có điều gì nhỏ bé vẫn âm thầm giữ bạn lại?",
        hint="Đôi khi chỉ là tiếng mưa ngoài cửa sổ hoặc một giấc ngủ trọn vẹn.",
        topic_slug="gratitude",
    ),
    NightlyPromptDef(
        key="growing_pains",
        question="Trưởng thành đã lấy đi của bạn điều gì mà thỉnh thoảng bạn vẫn thấy tiếc?",
        hint="Sự vô tư cũ, những người bạn từng thân, hay cảm giác ngày dài vô tận.",
        topic_slug="self-growth",
    ),
    NightlyPromptDef(
        key="wish_someone_asked",
        question="Đêm nay bạn ước có một người hỏi thăm mình câu gì nhất?",
        hint="Và nếu tự trả lời câu hỏi đó thật thành thật, bạn sẽ nói sao?",
        topic_slug="other",
    ),
)

PROMPT_BY_KEY: dict[str, NightlyPromptDef] = {p.key: p for p in NIGHTLY_PROMPTS}

_VN_TZ = timezone(timedelta(hours=7))


def night_cycle_date(now: datetime) -> date:
    """Return the 'night date' in UTC+7 (hours 00:00..04:59 belong to previous evening's night)."""
    local = now.astimezone(_VN_TZ)
    shifted = local - timedelta(hours=5)
    return shifted.date()


def get_nightly_prompt(now: datetime) -> tuple[date, NightlyPromptDef]:
    cycle_day = night_cycle_date(now)
    idx = cycle_day.toordinal() % len(NIGHTLY_PROMPTS)
    return cycle_day, NIGHTLY_PROMPTS[idx]


def resolve_prompt_question(prompt_key: str | None) -> str | None:
    if not prompt_key:
        return None
    found = PROMPT_BY_KEY.get(prompt_key)
    return found.question if found else None

