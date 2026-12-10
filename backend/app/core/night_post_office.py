"""Core catalogs & helpers for AFTERHOURS Night Post Office flagship features:

1. Soft Curfew night window (`22:00–05:00` UTC+7 by default) & Night Ticket quotes.
2. Unsent Letter recipient tags & Vietnamese labels ("Bưu Điện Thư Thất Lạc").
3. 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối") curated 3-round journeys & hard-rule filter.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from app.ai.safety.safety_agent import RuleHit, scan_rules

VIETNAM_TZ = timezone(timedelta(hours=7))


@dataclass(frozen=True)
class NightMoodInfo:
    key: str
    label: str
    short_desc: str


NIGHT_MOODS: tuple[NightMoodInfo, ...] = (
    NightMoodInfo("sleepless", "Mất ngủ", "Đầu óc cứ quay mãi dù mắt đã mỏi"),
    NightMoodInfo("adrift", "Chơi vơi", "Không hẳn buồn, chỉ thấy hơi lạc nhịp"),
    NightMoodInfo("overwhelmed", "Quá tải", "Một ngày dài vừa đi qua hơi nặng vai"),
    NightMoodInfo("nostalgic", "Hoài niệm", "Chợt nhớ về một người hoặc một mùa cũ"),
    NightMoodInfo("quiet_hope", "Nhẹ lòng hơn chút", "Tối nay yên ả, muốn giữ lại chút dịu dàng"),
    NightMoodInfo("need_listener", "Chỉ muốn có người nghe", "Không cần lời khuyên, chỉ cần một sự hiện diện"),
)

NIGHT_MOOD_BY_KEY: dict[str, NightMoodInfo] = {m.key: m for m in NIGHT_MOODS}


@dataclass(frozen=True)
class UnsentRecipientInfo:
    key: str
    label: str
    placeholder: str


UNSENT_RECIPIENTS: tuple[UnsentRecipientInfo, ...] = (
    UnsentRecipientInfo("ex_lover", "Gửi người yêu cũ", "Điều bạn từng muốn nói lần cuối nhưng thôi..."),
    UnsentRecipientInfo("parents", "Gửi bố / mẹ", "Những điều thương nhưng ngoài đời khó mở lời..."),
    UnsentRecipientInfo("past_self", "Gửi chính mình năm xưa", "Nếu gặp lại bản thân vài năm trước, bạn sẽ nói gì?"),
    UnsentRecipientInfo("lost_friend", "Gửi người bạn đã xa", "Một tình bạn từng rất thân rồi lặng lẽ thưa dần..."),
    UnsentRecipientInfo("departed", "Gửi người đã đi xa", "Những dòng còn dang dở gửi lên bầu trời đêm..."),
    UnsentRecipientInfo("unspoken_sorry", "Lời xin lỗi chưa kịp nói", "Một điều áy náy bạn vẫn giữ đến tận hôm nay..."),
    UnsentRecipientInfo("unspoken_thanks", "Lời cảm ơn chưa từng gửi", "Một lòng biết ơn nhỏ bạn chưa có dịp bày tỏ..."),
    UnsentRecipientInfo("someone_far", "Gửi một người ở rất xa", "Một cái tên không còn chung múi giờ hay chung con đường..."),
)

UNSENT_RECIPIENT_BY_KEY: dict[str, UnsentRecipientInfo] = {u.key: u for u in UNSENT_RECIPIENTS}


def resolve_unsent_recipient_label(key: str | None) -> str | None:
    if not key:
        return None
    item = UNSENT_RECIPIENT_BY_KEY.get(key)
    return item.label if item else None


@dataclass(frozen=True)
class DoorRoundPrompt:
    round_no: int
    title: str
    question: str
    hint: str


@dataclass(frozen=True)
class DoorJourney:
    mood_tag: str
    key: str
    title: str
    rounds: tuple[DoorRoundPrompt, DoorRoundPrompt, DoorRoundPrompt]


DOOR_JOURNEYS: dict[str, DoorJourney] = {
    "sleepless": DoorJourney(
        mood_tag="sleepless",
        key="journey_sleepless_v1",
        title="Hành lang của những người còn thức",
        rounds=(
            DoorRoundPrompt(
                1,
                "Cánh cửa I — Nhịp đêm",
                "Ngay lúc này, ý nghĩ nào đang kéo bạn ra khỏi giấc ngủ?",
                "Vài dòng thật lòng là đủ — cả hai gửi xong mới đồng thời mở khóa.",
            ),
            DoorRoundPrompt(
                2,
                "Cánh cửa II — Phía sau im lặng",
                "Có điều gì ban ngày bạn vẫn cười nói bình thường, nhưng tới khuya lại thấy nặng nhất?",
                "Không cần tỏ ra mạnh mẽ ở đây.",
            ),
            DoorRoundPrompt(
                3,
                "Cánh cửa III — Lời nhắn trước khi tắt đèn",
                "Sau khi đọc hai câu trả lời của người lạ bên kia, bạn muốn gửi lại họ một lời nhắn gì cho phần còn lại của đêm nay?",
                "Đừng kèm tên thật hay thông tin liên hệ.",
            ),
        ),
    ),
    "adrift": DoorJourney(
        mood_tag="adrift",
        key="journey_adrift_v1",
        title="Sân ga giữa hai chuyến tàu",
        rounds=(
            DoorRoundPrompt(
                1,
                "Cánh cửa I — Điểm đứng",
                "Nếu ví giai đoạn hiện tại của bạn như một khung cảnh lúc nửa đêm, nó trông ra sao?",
                "Viết theo hình ảnh đầu tiên hiện lên trong đầu.",
            ),
            DoorRoundPrompt(
                2,
                "Cánh cửa II — Điều chưa rõ tên",
                "Thứ khiến bạn thấy chênh vênh nhất gần đây là điều đã xảy ra, hay nỗi sợ điều sắp tới?",
                "Cả hai cùng gửi xong mới nhìn thấy câu trả lời của nhau.",
            ),
            DoorRoundPrompt(
                3,
                "Cánh cửa III — Chút ánh sáng mang theo",
                "Gửi cho người lạ vừa đi cùng bạn qua hai cánh cửa một điều nhỏ khiến bạn tin ngày mai vẫn đáng để thử.",
                "Một câu dịu dàng là đủ.",
            ),
        ),
    ),
    "overwhelmed": DoorJourney(
        mood_tag="overwhelmed",
        key="journey_overwhelmed_v1",
        title="Đặt ba lô xuống một chút",
        rounds=(
            DoorRoundPrompt(
                1,
                "Cánh cửa I — Trút gánh nặng",
                "Nếu đêm nay được đặt tạm một nỗi lo xuống trước cửa đến sáng mai mới nhặt lại, bạn sẽ đặt thứ gì xuống?",
                "Chỉ cần gọi tên nó ra.",
            ),
            DoorRoundPrompt(
                2,
                "Cánh cửa II — Kỳ vọng thầm lặng",
                "Bạn đang cố làm hài lòng ai — hay đang quá khắt khe với chính mình ở điểm nào?",
                "Người lạ kia chỉ thấy câu trả lời khi họ cũng mở lòng như bạn.",
            ),
            DoorRoundPrompt(
                3,
                "Cánh cửa III — Khoảng thở chung",
                "Nhắn lại cho người đồng hành đêm nay một câu mà chính bạn cũng ước ai đó nói với mình lúc mệt nhất.",
                "Giữ sự tử tế và ẩn danh.",
            ),
        ),
    ),
    "nostalgic": DoorJourney(
        mood_tag="nostalgic",
        key="journey_nostalgic_v1",
        title="Chiếc hộp ký ức cũ",
        rounds=(
            DoorRoundPrompt(
                1,
                "Cánh cửa I — Mùi vị ký ức",
                "Một chi tiết rất nhỏ (mùi hương, bài hát, góc phố, khung giờ) nào luôn làm bạn nhớ về một khoảng thời gian cũ?",
                "Không cần nhắc tên thật của ai.",
            ),
            DoorRoundPrompt(
                2,
                "Cánh cửa II — Điều còn ở lại",
                "Nếu được quay về đúng một buổi tối trong quá khứ chỉ để ngồi yên 10 phút, bạn chọn buổi tối nào?",
                "Gửi xong cả hai phía, cánh cửa thứ hai sẽ mở.",
            ),
            DoorRoundPrompt(
                3,
                "Cánh cửa III — Gấp lại nhẹ nhàng",
                "Gửi một lời nhắn cho người lạ kia trước khi cả hai rời khỏi chiếc hộp ký ức này.",
                "Sau vòng này, hai bạn có thể chọn nối tiếp qua hòm thư hoặc tạm biệt êm ái.",
            ),
        ),
    ),
    "quiet_hope": DoorJourney(
        mood_tag="quiet_hope",
        key="journey_quiet_hope_v1",
        title="Ngọn đèn bàn ấm",
        rounds=(
            DoorRoundPrompt(
                1,
                "Cánh cửa I — Một điều vừa đủ",
                "Hôm nay có khoảnh khắc nhỏ nào — dù chỉ vài giây — khiến bạn thấy dễ chịu hơn dự tính không?",
                "Đôi khi chỉ là một ly nước ấm hay cơn gió mát.",
            ),
            DoorRoundPrompt(
                2,
                "Cánh cửa II — Phiên bản đang lớn lên",
                "So với chính mình năm ngoái, có điều gì bạn thấy mình đã dịu dàng hoặc vững vàng hơn một chút?",
                "Chia sẻ thật lòng, không cần khiêm tốn quá đâu.",
            ),
            DoorRoundPrompt(
                3,
                "Cánh cửa III — Chuyền lửa",
                "Để lại cho người lạ bên kia cánh cửa một lời chúc nhỏ cho tuần mới của họ.",
                "Đơn giản và chân thành.",
            ),
        ),
    ),
    "need_listener": DoorJourney(
        mood_tag="need_listener",
        key="journey_need_listener_v1",
        title="Ghế trống bên quầy trà khuya",
        rounds=(
            DoorRoundPrompt(
                1,
                "Cánh cửa I — Nói ra cho nhẹ",
                "Nếu lúc này có người ngồi cạnh chỉ gật đầu lắng nghe mà không phán xét, bạn muốn kể chuyện gì đầu tiên?",
                "Viết như đang nói nhỏ trong phòng tối.",
            ),
            DoorRoundPrompt(
                2,
                "Cánh cửa II — Điều ít ai hỏi",
                "Có câu hỏi nào bạn rất mong ai đó hỏi mình thật lòng, nhưng lâu rồi chẳng ai hỏi?",
                "Cả hai cùng gửi, cánh cửa sẽ mở cùng lúc.",
            ),
            DoorRoundPrompt(
                3,
                "Cánh cửa III — Ngồi cạnh nhau một lát",
                "Sau khi nghe câu chuyện của người lạ kia, bạn muốn đáp lại họ điều gì thật ấm áp?",
                "Giữ không gian an toàn, không để lại thông tin liên hệ.",
            ),
        ),
    ),
}

NIGHT_TICKET_QUOTES: tuple[str, ...] = (
    "Đêm dài hơn khi đi một mình, nhưng dịu hơn khi biết vẫn có ô cửa khác sáng đèn.",
    "Không phải câu chuyện nào cũng cần lời khuyên — đôi khi chỉ cần có người đọc hết đến dòng cuối.",
    "Một lá thư không gửi đi được ngoài đời vẫn xứng đáng có một chỗ yên tĩnh để hạ cánh.",
    "Bạn đã đi qua trọn vẹn một ngày nữa. Phần còn lại cứ để ánh đèn đêm giữ hộ.",
    "Giữa hàng triệu người đang ngủ, cảm ơn vì bạn vẫn chọn tử tế với một người lạ.",
    "Có những điều chỉ thật sự nói được khi thành phố đã tắt đèn.",
    "Ngày mai có thể chưa giải quyết được hết, nhưng ít nhất đêm nay bạn không còn giữ một mình.",
)


@dataclass(frozen=True)
class NightWindowStatus:
    night_gate_enabled: bool
    is_night_open: bool
    soft_curfew_active: bool
    open_hour: int
    close_hour: int
    local_time_label: str
    night_date: date
    seconds_until_change: int
    next_open_at: datetime | None
    next_close_at: datetime | None
    soft_curfew_message: str


def compute_night_window(
    now_utc: datetime,
    *,
    night_gate_enabled: bool,
    open_hour: int = 22,
    close_hour: int = 5,
) -> NightWindowStatus:
    """Compute Vietnam (UTC+7) night window status (default 22:00 -> 05:00).

    Soft Curfew semantics:
    - During night hours (hour >= open_hour or hour < close_hour), the night post office is OPEN.
    - During daytime (close_hour <= hour < open_hour) when `night_gate_enabled=True`,
      `soft_curfew_active=True`: users can still register, read past letters, download their
      Night Ticket, AND pre-queue an unsent letter or Door 1 answer for tonight!
    """
    local_dt = now_utc.astimezone(VIETNAM_TZ)
    hour = local_dt.hour
    in_night_hours = (hour >= open_hour) or (hour < close_hour)

    # Night cycle date matches nightly_prompts: before close_hour belongs to previous calendar night.
    cycle_date = (local_dt - timedelta(days=1)).date() if hour < close_hour else local_dt.date()

    if in_night_hours:
        # Next close is today (if hour < close_hour) or tomorrow (if hour >= open_hour) at close_hour:00.
        close_day = local_dt.date() if hour < close_hour else (local_dt.date() + timedelta(days=1))
        next_close_local = datetime.combine(close_day, time(close_hour, 0), tzinfo=VIETNAM_TZ)
        secs = max(0, int((next_close_local - local_dt).total_seconds()))
        return NightWindowStatus(
            night_gate_enabled=night_gate_enabled,
            is_night_open=True,
            soft_curfew_active=False,
            open_hour=open_hour,
            close_hour=close_hour,
            local_time_label=local_dt.strftime("%H:%M"),
            night_date=cycle_date,
            seconds_until_change=secs,
            next_open_at=None,
            next_close_at=next_close_local.astimezone(timezone.utc),
            soft_curfew_message="Đèn Bưu Điện Đêm đang bật — bạn có thể viết, vớt thư và mở 3 Cánh Cửa ngay bây giờ.",
        )

    # Daytime: next open is today at open_hour:00 UTC+7.
    next_open_local = datetime.combine(local_dt.date(), time(open_hour, 0), tzinfo=VIETNAM_TZ)
    secs = max(0, int((next_open_local - local_dt).total_seconds()))
    soft_active = bool(night_gate_enabled)
    return NightWindowStatus(
        night_gate_enabled=night_gate_enabled,
        is_night_open=not soft_active,
        soft_curfew_active=soft_active,
        open_hour=open_hour,
        close_hour=close_hour,
        local_time_label=local_dt.strftime("%H:%M"),
        night_date=cycle_date,
        seconds_until_change=secs,
        next_open_at=next_open_local.astimezone(timezone.utc),
        next_close_at=None,
        soft_curfew_message=(
            f"Bưu Điện Đêm đang nghỉ ngày và sẽ bật đèn lúc {open_hour:02d}:00. "
            "Với chế độ khóa mềm, bạn vẫn có thể đọc lại hộp thư, tải Vé Đêm qua, "
            "hoặc gửi sẵn thư thất lạc và mở trước Cánh Cửa I để tối nay hệ thống tự kết nối."
            if soft_active
            else "Đèn đang bật ở chế độ thử nghiệm ban ngày — mọi nghi thức đêm đều sẵn sàng."
        ),
    )


def pick_night_quote(night_date: date) -> str:
    idx = (night_date - date(2026, 1, 1)).days % len(NIGHT_TICKET_QUOTES)
    return NIGHT_TICKET_QUOTES[idx]


@dataclass(frozen=True)
class DoorRuleCheckResult:
    outcome: str  # 'ok' | 'crisis' | 'blocked_rule'
    categories: list[str]
    rule_hits: list[str]


def evaluate_door_answer_rules(content: str) -> DoorRuleCheckResult:
    """Instant hard-rule filter for 3 Blind Doors answers.

    - Self-harm triggers -> 'crisis' (never exposed to partner; caller receives support resources).
    - Personal info / spam_scam / severe abuse triggers -> 'blocked_rule' (400 VALIDATION_ERROR so
      caller can edit and resubmit without exposing PII or links).
    - Clean -> 'ok' (publishes & unlocks immediately!).
    """
    hits: list[RuleHit] = scan_rules(content)
    if not hits:
        return DoorRuleCheckResult(outcome="ok", categories=[], rule_hits=[])

    categories = list(dict.fromkeys(h.category for h in hits))
    rule_names = [h.rule for h in hits]
    if any(h.support or h.category in ("self_harm_imminent", "self_harm_other") for h in hits):
        return DoorRuleCheckResult(outcome="crisis", categories=categories, rule_hits=rule_names)
    return DoorRuleCheckResult(outcome="blocked_rule", categories=categories, rule_hits=rule_names)

