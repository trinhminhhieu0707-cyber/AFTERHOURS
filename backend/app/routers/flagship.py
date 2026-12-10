"""Flagship "Night Post Office" endpoints:

1. Soft Curfew Night Gate, anonymous lit windows, warm glow, and privacy-safe Night Ticket:
   - `GET  /api/v1/night/status`
   - `POST /api/v1/night/checkin`
   - `POST /api/v1/night/glow`
   - `GET  /api/v1/night/ticket`
2. Unsent Letters Exchange ("Bưu Điện Thư Thất Lạc"):
   - `GET  /api/v1/unsent/today`
   - `POST /api/v1/unsent/pick`
3. 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối" — async simultaneous reveal + hard-rule filter):
   - `GET  /api/v1/doors`
   - `POST /api/v1/doors/enter`
   - `GET  /api/v1/doors/{session_id}`
   - `POST /api/v1/doors/{session_id}/answers`
   - `POST /api/v1/doors/{session_id}/continue`
   - `POST /api/v1/doors/{session_id}/close`
   - `POST /api/v1/doors/{session_id}/block`
   - `POST /api/v1/doors/{session_id}/report`
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from app.config import Settings
from app.core.dependencies import (
    get_app_settings,
    get_db,
    get_policy,
    get_rate_limiter,
    require_active_member,
    require_active_member_write,
    require_verified_member_write,
)
from app.core.errors import AppError, error_responses
from app.core.night_post_office import (
    DOOR_JOURNEYS,
    NIGHT_MOOD_BY_KEY,
    NIGHT_MOODS,
    UNSENT_RECIPIENTS,
    VIETNAM_TZ,
    compute_night_window,
    evaluate_door_answer_rules,
    pick_night_quote,
)
from app.core.policy import Actor, PolicyService
from app.core.rate_limit import (
    RATE_LIMIT_DOOR_ANSWER,
    RATE_LIMIT_DOOR_ENTER,
    RATE_LIMIT_NIGHT_GLOW,
    RATE_LIMIT_REPORT_CREATE,
    RateLimiter,
)
from app.core.support_resources import load_support_payload
from app.db.pool import Database
from app.routers.rituals import _hydrate_public_post
from app.schemas.common import ErrorCode
from app.schemas.flagship import (
    BlindDoorStatus,
    ContinueDoorResponse,
    DoorListResponse,
    DoorLobbyJourneyPreview,
    DoorRoundView,
    DoorSessionDetailResponse,
    DoorSessionSummary,
    EnterDoorRequest,
    EnterDoorResponse,
    NightCheckinRequest,
    NightGlowResponse,
    NightMood,
    NightMoodOption,
    NightStatusResponse,
    NightTicketResponse,
    PickUnsentRequest,
    PickUnsentResponse,
    ReportDoorRequest,
    SubmitDoorAnswerRequest,
    SubmitDoorAnswerResponse,
    UnsentRecipientOption,
    UnsentTodayResponse,
)
from app.schemas.post import UnsentRecipientTag
from app.schemas.report import ReportCreatedResponse

router = APIRouter(tags=["night-post-office"])

_REPORT_PRIORITY: dict[str, int] = {
    "self_harm": 3,
    "harassment": 2,
    "hate": 2,
    "sexual_content": 2,
    "privacy_leak": 2,
    "spam": 1,
    "other": 1,
}


def _upsert_checkin(cur, *, user_id: UUID, night_date, mood: str, now: datetime) -> None:
    cur.execute(
        """
        INSERT INTO night_checkins (user_id, night_date, mood, checked_in_at, updated_at)
        VALUES (%(uid)s, %(nd)s, %(mood)s, %(now)s, %(now)s)
        ON CONFLICT (user_id, night_date)
        DO UPDATE SET mood = EXCLUDED.mood, updated_at = EXCLUDED.updated_at
        """,
        {"uid": user_id, "nd": night_date, "mood": mood, "now": now},
    )


def _build_night_status(cur, *, actor: Actor, now: datetime, settings: Settings) -> NightStatusResponse:
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )

    cur.execute(
        """
        SELECT mood, user_id, warmth_received
        FROM night_checkins
        WHERE night_date = %(nd)s
        ORDER BY updated_at DESC
        LIMIT 24
        """,
        {"nd": win.night_date},
    )
    recent_rows = cur.fetchall()

    cur.execute(
        "SELECT count(*) AS total FROM night_checkins WHERE night_date = %(nd)s",
        {"nd": win.night_date},
    )
    total_awake = int(cur.fetchone()["total"])

    cur.execute(
        """
        SELECT mood, warmth_received
        FROM night_checkins
        WHERE user_id = %(uid)s AND night_date = %(nd)s
        """,
        {"uid": actor.user_id, "nd": win.night_date},
    )
    mine = cur.fetchone()

    cur.execute(
        "SELECT count(*) AS total_nights FROM night_checkins WHERE user_id = %(uid)s",
        {"uid": actor.user_id},
    )
    total_nights = int(cur.fetchone()["total_nights"])

    if total_awake == 0:
        awake_label = "Bạn có thể là người đầu tiên thắp đèn cho ca đêm nay."
    elif total_awake == 1 and mine is not None:
        awake_label = "Ô cửa sổ của bạn đang sáng đèn — những ánh đèn khác sẽ sớm ghé qua."
    elif total_awake < 5:
        awake_label = "Vài ô cửa sổ đang cùng sáng đèn với bạn đêm nay."
    else:
        awake_label = f"{total_awake} ô cửa sổ đang còn sáng đèn cùng bạn đêm nay."

    lights = [NightMood(r["mood"]) for r in recent_rows if r["mood"] in NightMood._value2member_map_]
    mood_options = [
        NightMoodOption(key=NightMood(m.key), label=m.label, short_desc=m.short_desc)
        for m in NIGHT_MOODS
    ]

    return NightStatusResponse(
        night_gate_enabled=win.night_gate_enabled,
        is_night_open=win.is_night_open,
        soft_curfew_active=win.soft_curfew_active,
        open_hour=win.open_hour,
        close_hour=win.close_hour,
        local_time_label=win.local_time_label,
        night_date=win.night_date,
        seconds_until_change=win.seconds_until_change,
        next_open_at=win.next_open_at,
        next_close_at=win.next_close_at,
        soft_curfew_message=win.soft_curfew_message,
        awake_label=awake_label,
        window_lights=lights,
        my_mood=NightMood(mine["mood"]) if mine is not None else None,
        my_warmth_received=int(mine["warmth_received"]) if mine is not None else 0,
        my_total_nights=total_nights,
        mood_options=mood_options,
    )


# =====================================================================
# 1. NIGHT GATE, LIT WINDOWS, WARM GLOW & NIGHT TICKET
# =====================================================================
@router.get(
    "/night/status",
    status_code=200,
    response_model=NightStatusResponse,
    summary="Get Soft Curfew night window state, anonymous lit windows, and tonight's check-in mood",
    responses=error_responses(401, 403, 429),
)
def get_night_status(
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> NightStatusResponse:
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            return _build_night_status(cur, actor=actor, now=now, settings=settings)


@router.post(
    "/night/checkin",
    status_code=200,
    response_model=NightStatusResponse,
    summary="Light up your anonymous window for tonight with your current mood",
    responses=error_responses(400, 401, 403, 429),
)
def checkin_night_mood(
    body: NightCheckinRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> NightStatusResponse:
    now = request.app.state.clock.now()
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )
    with db.connection() as conn:
        with conn.cursor() as cur:
            _upsert_checkin(cur, user_id=actor.user_id, night_date=win.night_date, mood=body.mood.value, now=now)
            status_dto = _build_night_status(cur, actor=actor, now=now, settings=settings)
        conn.commit()
    return status_dto


@router.post(
    "/night/glow",
    status_code=200,
    response_model=NightGlowResponse,
    summary="Send a silent warm glow to one random anonymous lit window tonight",
    responses=error_responses(401, 403, 429),
)
def send_night_glow(
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> NightGlowResponse:
    rate_limiter.check(f"night_glow:{actor.user_id}", *RATE_LIMIT_NIGHT_GLOW)
    now = request.app.state.clock.now()
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT nc.id
                FROM night_checkins nc
                JOIN users u ON u.id = nc.user_id AND u.status = 'active'
                WHERE nc.night_date = %(nd)s
                  AND nc.user_id <> %(uid)s
                  AND NOT EXISTS (
                      SELECT 1 FROM blocked_pairs bp
                      WHERE bp.user_a = %(uid)s AND bp.user_b = nc.user_id
                  )
                ORDER BY random()
                LIMIT 1
                """,
                {"nd": win.night_date, "uid": actor.user_id},
            )
            target = cur.fetchone()
            if target is None:
                return NightGlowResponse(
                    sent=False,
                    message="Bạn đang là ánh đèn sớm nhất đêm nay — tia ấm này sẽ ở lại chờ người tiếp theo ghé qua.",
                )
            cur.execute(
                """
                UPDATE night_checkins
                SET warmth_received = warmth_received + 1
                WHERE id = %(cid)s
                """,
                {"cid": target["id"]},
            )
        conn.commit()

    return NightGlowResponse(
        sent=True,
        message="Một tia đèn ấm vừa khẽ gõ lên ô cửa sổ của một người lạ cùng thức đêm nay.",
    )


@router.get(
    "/night/ticket",
    status_code=200,
    response_model=NightTicketResponse,
    summary="Get a privacy-safe Night Ticket summary for local PNG Story rendering (zero PII/content)",
    responses=error_responses(401, 403, 429),
)
def get_night_ticket(
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> NightTicketResponse:
    now = request.app.state.clock.now()
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT night_date, mood, warmth_received, checked_in_at
                FROM night_checkins
                WHERE user_id = %(uid)s
                ORDER BY night_date DESC
                LIMIT 1
                """,
                {"uid": actor.user_id},
            )
            latest_checkin = cur.fetchone()

            cur.execute(
                "SELECT count(*) AS total_nights FROM night_checkins WHERE user_id = %(uid)s",
                {"uid": actor.user_id},
            )
            total_nights = max(1, int(cur.fetchone()["total_nights"]))

            ticket_date = latest_checkin["night_date"] if latest_checkin is not None else win.night_date
            checked_at = latest_checkin["checked_in_at"] if latest_checkin is not None else now
            checked_local = checked_at.astimezone(VIETNAM_TZ).strftime("%H:%M")

            cycle_start = datetime.combine(ticket_date, time(settings.night_close_hour, 0), tzinfo=VIETNAM_TZ).astimezone(
                timezone.utc
            )
            cycle_end = cycle_start + timedelta(days=1)

            cur.execute(
                """
                SELECT count(*) FILTER (WHERE unsent_recipient IS NULL AND is_door_anchor = false) AS posts_cnt,
                       count(*) FILTER (WHERE unsent_recipient IS NOT NULL) AS unsent_cnt
                FROM posts
                WHERE user_id = %(uid)s
                  AND created_at >= %(start)s AND created_at < %(end)s
                """,
                {"uid": actor.user_id, "start": cycle_start, "end": cycle_end},
            )
            p_counts = cur.fetchone()
            posts_cnt = int(p_counts["posts_cnt"])
            unsent_cnt = int(p_counts["unsent_cnt"])

            cur.execute(
                """
                SELECT count(*) AS cnt
                FROM letter_messages
                WHERE sender_id = %(uid)s
                  AND created_at >= %(start)s AND created_at < %(end)s
                """,
                {"uid": actor.user_id, "start": cycle_start, "end": cycle_end},
            )
            letters_cnt = int(cur.fetchone()["cnt"])

            cur.execute(
                """
                SELECT count(*) AS cnt
                FROM blind_door_sessions
                WHERE (user_a = %(uid)s OR user_b = %(uid)s)
                  AND updated_at >= %(start)s AND updated_at < %(end)s
                """,
                {"uid": actor.user_id, "start": cycle_start, "end": cycle_end},
            )
            doors_cnt = int(cur.fetchone()["cnt"])

            cur.execute(
                """
                SELECT count(*) AS cnt
                FROM resonances r
                JOIN posts p ON p.id = r.post_id
                WHERE p.user_id = %(uid)s
                  AND r.created_at >= %(start)s AND r.created_at < %(end)s
                """,
                {"uid": actor.user_id, "start": cycle_start, "end": cycle_end},
            )
            resonances_received = int(cur.fetchone()["cnt"])

    warmth_received = int(latest_checkin["warmth_received"]) if latest_checkin is not None else 0
    mood_key = NightMood(latest_checkin["mood"]) if latest_checkin is not None else None
    mood_label = NIGHT_MOOD_BY_KEY[mood_key.value].label if mood_key is not None else "Thức cùng thành phố"

    summary_lines: list[str] = []
    if unsent_cnt > 0:
        summary_lines.append(f"Đã thả {unsent_cnt} lá thư thất lạc vào Bưu Điện Đêm")
    if posts_cnt > 0:
        summary_lines.append(f"Đã gửi xuống {posts_cnt} dòng tâm sự ẩn danh")
    if doors_cnt > 0:
        summary_lines.append(f"Đã bước qua hành trình 3 Cánh Cửa cùng người lạ")
    if letters_cnt > 0:
        summary_lines.append(f"Đã gửi đi {letters_cnt} lá thư hồi đáp trong đêm")
    if resonances_received > 0 or warmth_received > 0:
        summary_lines.append("Có người lạ cùng thức đã gửi hơi ấm tới ô cửa sổ của bạn")
    if not summary_lines:
        summary_lines.append("Đã dừng chân nghỉ một nhịp lặng lẽ tại Bưu Điện Đêm")

    return NightTicketResponse(
        ticket_no=f"AH-{total_nights:04d}",
        night_date=ticket_date,
        checked_in_time=checked_local,
        night_count=total_nights,
        mood_key=mood_key,
        mood_label=mood_label,
        summary_lines=summary_lines,
        closing_quote=pick_night_quote(ticket_date),
    )


# =====================================================================
# 2. UNSENT LETTERS EXCHANGE ("Bưu Điện Thư Thất Lạc")
# =====================================================================
def _recipient_options() -> list[UnsentRecipientOption]:
    return [
        UnsentRecipientOption(
            key=UnsentRecipientTag(u.key),
            label=u.label,
            placeholder=u.placeholder,
        )
        for u in UNSENT_RECIPIENTS
    ]


@router.get(
    "/unsent/today",
    status_code=200,
    response_model=UnsentTodayResponse,
    summary="List unsent letters the caller has picked up to listen to tonight",
    responses=error_responses(401, 403, 429),
)
def get_today_unsent_pickups(
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> UnsentTodayResponse:
    now = request.app.state.clock.now()
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )
    limit = settings.unsent_pickup_daily_limit

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT post_id
                FROM unsent_pickups
                WHERE user_id = %(uid)s AND picked_on = %(today)s
                ORDER BY created_at DESC
                """,
                {"uid": actor.user_id, "today": win.night_date},
            )
            rows = cur.fetchall()
            items = []
            for r in rows:
                post_dto = _hydrate_public_post(cur, post_id=r["post_id"], actor_id=actor.user_id)
                if post_dto is not None:
                    items.append(post_dto)

    picked_count = len(rows)
    return UnsentTodayResponse(
        night_date=win.night_date,
        picked_today_count=picked_count,
        limit_per_night=limit,
        remaining_today=max(0, limit - picked_count),
        recipient_options=_recipient_options(),
        items=items,
    )


@router.post(
    "/unsent/pick",
    status_code=200,
    response_model=PickUnsentResponse,
    summary="Pick 1 unseen Unsent Letter to read and optionally send a compassionate proxy reply",
    responses=error_responses(400, 401, 403, 429),
)
def pick_unsent_letter(
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    body: PickUnsentRequest | None = None,
) -> PickUnsentResponse:
    now = request.app.state.clock.now()
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )
    limit = settings.unsent_pickup_daily_limit
    recipient_tag = body.recipient_tag.value if (body is not None and body.recipient_tag is not None) else None

    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM users WHERE id = %(uid)s FOR UPDATE", {"uid": actor.user_id})
            cur.execute(
                """
                SELECT count(*) AS cnt
                FROM unsent_pickups
                WHERE user_id = %(uid)s AND picked_on = %(today)s
                """,
                {"uid": actor.user_id, "today": win.night_date},
            )
            picked_count = int(cur.fetchone()["cnt"])
            if picked_count >= limit:
                return PickUnsentResponse(
                    night_date=win.night_date,
                    status="limit_reached",
                    remaining_today=0,
                    limit_per_night=limit,
                    post=None,
                )

            recipient_clause = "AND p.unsent_recipient = %(rtag)s" if recipient_tag is not None else ""
            cur.execute(
                f"""
                SELECT p.id
                FROM posts p
                JOIN users u ON u.id = p.user_id AND u.status = 'active'
                WHERE p.status = 'published'
                  AND p.is_door_anchor = false
                  AND p.unsent_recipient IS NOT NULL
                  AND p.allow_proxy_reply = true
                  AND p.user_id <> %(uid)s
                  {recipient_clause}
                  AND NOT EXISTS (
                      SELECT 1 FROM blocked_pairs bp
                      WHERE bp.user_a = %(uid)s AND bp.user_b = p.user_id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM unsent_pickups up
                      WHERE up.user_id = %(uid)s AND up.post_id = p.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM daily_bottles db
                      WHERE db.user_id = %(uid)s AND db.post_id = p.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM similar_impressions si
                      WHERE si.user_id = %(uid)s AND si.recommended_post_id = p.id
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM letter_threads lt
                      WHERE lt.post_id = p.id AND (lt.initiator_id = %(uid)s OR lt.author_id = %(uid)s)
                  )
                ORDER BY random()
                LIMIT 1
                """,
                {"uid": actor.user_id, "rtag": recipient_tag},
            )
            cand = cur.fetchone()
            if cand is None:
                return PickUnsentResponse(
                    night_date=win.night_date,
                    status="empty_post_office",
                    remaining_today=max(0, limit - picked_count),
                    limit_per_night=limit,
                    post=None,
                )

            picked_post_id = cand["id"]
            cur.execute(
                """
                INSERT INTO unsent_pickups (user_id, post_id, picked_on, created_at)
                VALUES (%(uid)s, %(pid)s, %(today)s, %(now)s)
                """,
                {"uid": actor.user_id, "pid": picked_post_id, "today": win.night_date, "now": now},
            )
            post_dto = _hydrate_public_post(cur, post_id=picked_post_id, actor_id=actor.user_id)
        conn.commit()

    return PickUnsentResponse(
        night_date=win.night_date,
        status="picked",
        remaining_today=max(0, limit - (picked_count + 1)),
        limit_per_night=limit,
        post=post_dto,
    )


# =====================================================================
# 3. THREE BLIND DOORS ("3 Cánh Cửa Trong Bóng Tối" — Simultaneous Reveal)
# =====================================================================
def _hydrate_door_detail(
    cur,
    *,
    session_row: dict,
    actor_id: UUID,
    queued_for_night: bool = False,
) -> DoorSessionDetailResponse:
    sid = session_row["id"]
    mood_tag = session_row["mood_tag"]
    journey = DOOR_JOURNEYS[mood_tag]
    mood_info = NIGHT_MOOD_BY_KEY[mood_tag]

    cur.execute(
        """
        SELECT round_no, user_id, content
        FROM blind_door_answers
        WHERE session_id = %(sid)s AND status = 'published'
        ORDER BY round_no ASC
        """,
        {"sid": sid},
    )
    ans_rows = cur.fetchall()

    my_by_round: dict[int, str] = {}
    partner_by_round: dict[int, str] = {}
    for ar in ans_rows:
        rno = int(ar["round_no"])
        if ar["user_id"] == actor_id:
            my_by_round[rno] = ar["content"]
        else:
            partner_by_round[rno] = ar["content"]

    rounds: list[DoorRoundView] = []
    for rp in journey.rounds:
        mine = my_by_round.get(rp.round_no)
        partner = partner_by_round.get(rp.round_no)
        unlocked = mine is not None and partner is not None
        rounds.append(
            DoorRoundView(
                round_no=rp.round_no,
                title=rp.title,
                question=rp.question,
                hint=rp.hint,
                my_answer=mine,
                partner_submitted=partner is not None,
                unlocked=unlocked,
                # CRITICAL PRIVACY INVARIANT: never expose partner's answer before simultaneous unlock.
                partner_answer=partner if unlocked else None,
            )
        )

    is_a = actor_id == session_row["user_a"]
    my_want = bool(session_row["a_want_continue"] if is_a else session_row["b_want_continue"])
    partner_want = bool(session_row["b_want_continue"] if is_a else session_row["a_want_continue"])
    status_enum = BlindDoorStatus(session_row["status"])

    return DoorSessionDetailResponse(
        id=sid,
        mood_tag=NightMood(mood_tag),
        mood_label=mood_info.label,
        journey_title=journey.title,
        status=status_enum,
        current_round=int(session_row["current_round"]),
        rounds=rounds,
        can_continue_to_letters=status_enum == BlindDoorStatus.completed,
        my_want_continue=my_want,
        partner_want_continue=partner_want,
        converted_thread_id=session_row["converted_thread_id"],
        queued_for_night=queued_for_night,
        created_at=session_row["created_at"],
        updated_at=session_row["updated_at"],
    )


def _check_door_rules_or_raise(content: str, settings: Settings):
    check = evaluate_door_answer_rules(content)
    if check.outcome == "crisis":
        return "crisis", load_support_payload(settings.resolved_support_resources_path)
    if check.outcome == "blocked_rule":
        raise AppError(
            400,
            ErrorCode.VALIDATION_ERROR,
            "Câu trả lời chứa thông tin liên hệ hoặc đường dẫn không phù hợp — bạn hãy chỉnh lại mà không kèm SĐT, email, tài khoản mạng xã hội hay link nhé.",
            details={"rule_categories": check.categories},
        )
    return "ok", None


@router.get(
    "/doors",
    status_code=200,
    response_model=DoorListResponse,
    summary="List caller's 3 Blind Doors sessions and which moods currently have a stranger waiting",
    responses=error_responses(401, 403, 429),
)
def list_doors(
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member)],
    db: Annotated[Database, Depends(get_db)],
) -> DoorListResponse:
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT s.mood_tag
                FROM blind_door_sessions s
                JOIN users ua ON ua.id = s.user_a AND ua.status = 'active'
                WHERE s.status = 'waiting_match'
                  AND s.user_a <> %(uid)s
                  AND s.expires_at > %(now)s
                  AND NOT EXISTS (
                      SELECT 1 FROM blocked_pairs bp
                      WHERE bp.user_a = %(uid)s AND bp.user_b = s.user_a
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM blind_door_sessions existing
                      WHERE existing.status IN ('waiting_match', 'active', 'completed')
                        AND (
                            (existing.user_a = %(uid)s AND existing.user_b = s.user_a)
                            OR (existing.user_a = s.user_a AND existing.user_b = %(uid)s)
                        )
                  )
                """,
                {"uid": actor.user_id, "now": now},
            )
            waiting_set = {r["mood_tag"] for r in cur.fetchall()}

            cur.execute(
                """
                SELECT s.id, s.mood_tag, s.status, s.current_round, s.converted_thread_id, s.updated_at,
                       EXISTS (
                           SELECT 1 FROM blind_door_answers a
                           WHERE a.session_id = s.id AND a.round_no = s.current_round
                             AND a.user_id = %(uid)s AND a.status = 'published'
                       ) AS my_cur_submitted,
                       EXISTS (
                           SELECT 1 FROM blind_door_answers a
                           WHERE a.session_id = s.id AND a.round_no = s.current_round
                             AND a.user_id <> %(uid)s AND a.status = 'published'
                       ) AS partner_cur_submitted
                FROM blind_door_sessions s
                WHERE s.user_a = %(uid)s OR s.user_b = %(uid)s
                ORDER BY s.updated_at DESC
                LIMIT 20
                """,
                {"uid": actor.user_id},
            )
            s_rows = cur.fetchall()

    journeys = [
        DoorLobbyJourneyPreview(
            mood_tag=NightMood(m.key),
            mood_label=m.label,
            short_desc=m.short_desc,
            journey_title=DOOR_JOURNEYS[m.key].title,
            door_1_question=DOOR_JOURNEYS[m.key].rounds[0].question,
            door_1_hint=DOOR_JOURNEYS[m.key].rounds[0].hint,
            has_waiting_stranger=m.key in waiting_set,
        )
        for m in NIGHT_MOODS
    ]

    sessions: list[DoorSessionSummary] = []
    active_count = 0
    action_needed_count = 0
    for sr in s_rows:
        st = BlindDoorStatus(sr["status"])
        if st in (BlindDoorStatus.waiting_match, BlindDoorStatus.active):
            active_count += 1
        needs_turn = st == BlindDoorStatus.active and not bool(sr["my_cur_submitted"])
        partner_waiting = needs_turn and bool(sr["partner_cur_submitted"])
        if needs_turn or st == BlindDoorStatus.completed:
            action_needed_count += 1
        mood_info = NIGHT_MOOD_BY_KEY[sr["mood_tag"]]
        sessions.append(
            DoorSessionSummary(
                id=sr["id"],
                mood_tag=NightMood(sr["mood_tag"]),
                mood_label=mood_info.label,
                journey_title=DOOR_JOURNEYS[sr["mood_tag"]].title,
                status=st,
                current_round=int(sr["current_round"]),
                needs_my_turn=needs_turn,
                partner_waiting_on_me=partner_waiting,
                converted_thread_id=sr["converted_thread_id"],
                updated_at=sr["updated_at"],
            )
        )

    return DoorListResponse(
        waiting_moods=[NightMood(k) for k in waiting_set if k in NightMood._value2member_map_],
        active_count=active_count,
        action_needed_count=action_needed_count,
        journeys=journeys,
        sessions=sessions,
    )


@router.post(
    "/doors/enter",
    status_code=201,
    response_model=EnterDoorResponse,
    summary="Enter 3 Blind Doors by submitting Door 1 immediately (async match + instant hard-rule filter)",
    responses=error_responses(400, 401, 403, 409, 429),
)
def enter_blind_doors(
    body: EnterDoorRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> EnterDoorResponse:
    rate_limiter.check(f"door_enter:{actor.user_id}", *RATE_LIMIT_DOOR_ENTER)

    rule_status, support = _check_door_rules_or_raise(body.round_1_answer, settings)
    if rule_status == "crisis":
        return EnterDoorResponse(outcome="crisis", queued_for_night=False, session=None, support=support)

    now = request.app.state.clock.now()
    ttl = timedelta(hours=settings.door_session_ttl_hours)
    expires_at = now + ttl
    mood_key = body.mood_tag.value
    journey = DOOR_JOURNEYS[mood_key]
    win = compute_night_window(
        now,
        night_gate_enabled=settings.night_gate_enabled,
        open_hour=settings.night_open_hour,
        close_hour=settings.night_close_hour,
    )

    with db.connection() as conn:
        with conn.cursor() as cur:
            # Serialize concurrent enter calls by the same user.
            cur.execute("SELECT id FROM users WHERE id = %(uid)s FOR UPDATE", {"uid": actor.user_id})
            cur.execute(
                """
                SELECT count(*) AS cnt
                FROM blind_door_sessions
                WHERE status IN ('waiting_match', 'active')
                  AND (user_a = %(uid)s OR user_b = %(uid)s)
                """,
                {"uid": actor.user_id},
            )
            open_cnt = int(cur.fetchone()["cnt"])
            if open_cnt >= settings.door_max_concurrent_sessions:
                raise AppError(
                    409,
                    ErrorCode.THREAD_LIMIT_REACHED,
                    "Bạn đang có tối đa số hành trình 3 Cánh Cửa đang mở; hãy hoàn thành hoặc khép bớt trước khi mở cánh cửa mới.",
                )

            cur.execute(
                """
                SELECT 1 FROM blind_door_sessions
                WHERE user_a = %(uid)s AND mood_tag = %(mood)s AND status = 'waiting_match'
                LIMIT 1
                """,
                {"uid": actor.user_id, "mood": mood_key},
            )
            if cur.fetchone() is not None:
                raise AppError(
                    409,
                    ErrorCode.THREAD_EXISTS,
                    "Bạn đã có một cánh cửa đang chờ ghép ở tâm trạng này rồi.",
                )

            # Concurrency-safe matchmaking via FOR UPDATE SKIP LOCKED.
            cur.execute(
                """
                SELECT s.id
                FROM blind_door_sessions s
                JOIN users ua ON ua.id = s.user_a AND ua.status = 'active'
                WHERE s.status = 'waiting_match'
                  AND s.mood_tag = %(mood)s
                  AND s.user_a <> %(uid)s
                  AND s.expires_at > %(now)s
                  AND NOT EXISTS (
                      SELECT 1 FROM blocked_pairs bp
                      WHERE bp.user_a = %(uid)s AND bp.user_b = s.user_a
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM blind_door_sessions existing
                      WHERE existing.status IN ('waiting_match', 'active', 'completed')
                        AND (
                            (existing.user_a = %(uid)s AND existing.user_b = s.user_a)
                            OR (existing.user_a = s.user_a AND existing.user_b = %(uid)s)
                        )
                  )
                ORDER BY s.created_at ASC
                FOR UPDATE OF s SKIP LOCKED
                LIMIT 1
                """,
                {"mood": mood_key, "uid": actor.user_id, "now": now},
            )
            waiting_row = cur.fetchone()

            if waiting_row is not None:
                sid = waiting_row["id"]
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET user_b = %(uid)s,
                        status = 'active',
                        current_round = 2,
                        expires_at = %(exp)s,
                        updated_at = %(now)s
                    WHERE id = %(sid)s
                    RETURNING id, mood_tag, prompt_set_key, user_a, user_b, status,
                              current_round, a_want_continue, b_want_continue,
                              converted_thread_id, expires_at, created_at, updated_at
                    """,
                    {"uid": actor.user_id, "exp": expires_at, "now": now, "sid": sid},
                )
                session_row = dict(cur.fetchone())
                cur.execute(
                    """
                    INSERT INTO blind_door_answers (session_id, round_no, user_id, content, status, created_at)
                    VALUES (%(sid)s, 1, %(uid)s, %(content)s, 'published', %(now)s)
                    """,
                    {"sid": sid, "uid": actor.user_id, "content": body.round_1_answer, "now": now},
                )
                outcome = "matched"
            else:
                cur.execute(
                    """
                    INSERT INTO blind_door_sessions (
                        mood_tag, prompt_set_key, user_a, status, current_round,
                        expires_at, created_at, updated_at
                    )
                    VALUES (
                        %(mood)s, %(pkey)s, %(uid)s, 'waiting_match', 1,
                        %(exp)s, %(now)s, %(now)s
                    )
                    RETURNING id, mood_tag, prompt_set_key, user_a, user_b, status,
                              current_round, a_want_continue, b_want_continue,
                              converted_thread_id, expires_at, created_at, updated_at
                    """,
                    {
                        "mood": mood_key,
                        "pkey": journey.key,
                        "uid": actor.user_id,
                        "exp": expires_at,
                        "now": now,
                    },
                )
                session_row = dict(cur.fetchone())
                cur.execute(
                    """
                    INSERT INTO blind_door_answers (session_id, round_no, user_id, content, status, created_at)
                    VALUES (%(sid)s, 1, %(uid)s, %(content)s, 'published', %(now)s)
                    """,
                    {
                        "sid": session_row["id"],
                        "uid": actor.user_id,
                        "content": body.round_1_answer,
                        "now": now,
                    },
                )
                outcome = "waiting_match"

            _upsert_checkin(cur, user_id=actor.user_id, night_date=win.night_date, mood=mood_key, now=now)
            detail = _hydrate_door_detail(
                cur,
                session_row=session_row,
                actor_id=actor.user_id,
                queued_for_night=win.soft_curfew_active,
            )
        conn.commit()

    return EnterDoorResponse(
        outcome=outcome,
        queued_for_night=win.soft_curfew_active,
        session=detail,
        support=None,
    )


@router.get(
    "/doors/{session_id}",
    status_code=200,
    response_model=DoorSessionDetailResponse,
    summary="Read a 3 Blind Doors session (partner answers stay hidden until both submit each round)",
    responses=error_responses(401, 403, 404, 429),
)
def get_door_session(
    session_id: UUID,
    actor: Annotated[Actor, Depends(require_active_member)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> DoorSessionDetailResponse:
    with db.connection() as conn:
        with conn.cursor() as cur:
            s_row = policy.authorize_door_participant(cur, actor, session_id)
            return _hydrate_door_detail(cur, session_row=s_row, actor_id=actor.user_id)


@router.post(
    "/doors/{session_id}/answers",
    status_code=201,
    response_model=SubmitDoorAnswerResponse,
    summary="Submit Round 2 or Round 3 answer (instant hard-rule filter + simultaneous unlock)",
    responses=error_responses(400, 401, 403, 404, 409, 429),
)
def submit_door_answer(
    session_id: UUID,
    body: SubmitDoorAnswerRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> SubmitDoorAnswerResponse:
    rate_limiter.check(f"door_answer:{actor.user_id}", *RATE_LIMIT_DOOR_ANSWER)

    rule_status, support = _check_door_rules_or_raise(body.content, settings)
    if rule_status == "crisis":
        return SubmitDoorAnswerResponse(outcome="crisis", session=None, support=support)

    now = request.app.state.clock.now()
    ttl = timedelta(hours=settings.door_session_ttl_hours)

    with db.connection() as conn:
        with conn.cursor() as cur:
            s_row = policy.authorize_door_participant(cur, actor, session_id, for_update=True)
            partner_id = s_row["partner_id"]
            if s_row["status"] == "blocked" or (
                partner_id is not None and policy.is_blocked(cur, actor.user_id, partner_id)
            ):
                raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")
            if s_row["status"] != "active":
                raise AppError(409, ErrorCode.THREAD_NOT_OPEN, "Door journey is not currently active.")
            if body.round_no != int(s_row["current_round"]):
                raise AppError(
                    400,
                    ErrorCode.VALIDATION_ERROR,
                    f"Expected answer for round {s_row['current_round']}.",
                )

            cur.execute(
                """
                SELECT 1 FROM blind_door_answers
                WHERE session_id = %(sid)s AND round_no = %(rno)s AND user_id = %(uid)s
                LIMIT 1
                """,
                {"sid": session_id, "rno": body.round_no, "uid": actor.user_id},
            )
            if cur.fetchone() is not None:
                raise AppError(
                    409,
                    ErrorCode.MESSAGE_IN_FLIGHT,
                    "You have already submitted your answer for this door.",
                )

            cur.execute(
                """
                INSERT INTO blind_door_answers (session_id, round_no, user_id, content, status, created_at)
                VALUES (%(sid)s, %(rno)s, %(uid)s, %(content)s, 'published', %(now)s)
                """,
                {
                    "sid": session_id,
                    "rno": body.round_no,
                    "uid": actor.user_id,
                    "content": body.content,
                    "now": now,
                },
            )

            cur.execute(
                """
                SELECT 1 FROM blind_door_answers
                WHERE session_id = %(sid)s AND round_no = %(rno)s
                  AND user_id <> %(uid)s AND status = 'published'
                LIMIT 1
                """,
                {"sid": session_id, "rno": body.round_no, "uid": actor.user_id},
            )
            partner_done = cur.fetchone() is not None

            if partner_done and body.round_no == 2:
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET current_round = 3, expires_at = %(exp)s, updated_at = %(now)s
                    WHERE id = %(sid)s
                    RETURNING id, mood_tag, prompt_set_key, user_a, user_b, status,
                              current_round, a_want_continue, b_want_continue,
                              converted_thread_id, expires_at, created_at, updated_at
                    """,
                    {"exp": now + ttl, "now": now, "sid": session_id},
                )
                s_row = dict(cur.fetchone())
                outcome = "round_unlocked"
            elif partner_done and body.round_no == 3:
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET status = 'completed', updated_at = %(now)s
                    WHERE id = %(sid)s
                    RETURNING id, mood_tag, prompt_set_key, user_a, user_b, status,
                              current_round, a_want_continue, b_want_continue,
                              converted_thread_id, expires_at, created_at, updated_at
                    """,
                    {"now": now, "sid": session_id},
                )
                s_row = dict(cur.fetchone())
                outcome = "journey_completed"
            else:
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET expires_at = %(exp)s, updated_at = %(now)s
                    WHERE id = %(sid)s
                    RETURNING id, mood_tag, prompt_set_key, user_a, user_b, status,
                              current_round, a_want_continue, b_want_continue,
                              converted_thread_id, expires_at, created_at, updated_at
                    """,
                    {"exp": now + ttl, "now": now, "sid": session_id},
                )
                s_row = dict(cur.fetchone())
                outcome = "submitted_waiting"

            detail = _hydrate_door_detail(cur, session_row=s_row, actor_id=actor.user_id)
        conn.commit()

    return SubmitDoorAnswerResponse(outcome=outcome, session=detail, support=None)


@router.post(
    "/doors/{session_id}/continue",
    status_code=200,
    response_model=ContinueDoorResponse,
    summary="Mutually convert a completed 3 Blind Doors journey into an active delayed letter thread",
    responses=error_responses(401, 403, 404, 409, 429),
)
def continue_door_to_letters(
    session_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_verified_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> ContinueDoorResponse:
    now = request.app.state.clock.now()

    with db.connection() as conn:
        with conn.cursor() as cur:
            s_row = policy.authorize_door_participant(cur, actor, session_id, for_update=True)
            partner_id = s_row["partner_id"]
            if s_row["status"] == "blocked" or (
                partner_id is not None and policy.is_blocked(cur, actor.user_id, partner_id)
            ):
                raise AppError(403, ErrorCode.ACTION_NOT_ALLOWED, "This action is not allowed.")

            if s_row["status"] == "converted":
                return ContinueDoorResponse(
                    status=BlindDoorStatus.converted,
                    converted=True,
                    my_want_continue=True,
                    partner_want_continue=True,
                    converted_thread_id=s_row["converted_thread_id"],
                )

            if s_row["status"] != "completed" or partner_id is None:
                raise AppError(409, ErrorCode.THREAD_NOT_OPEN, "Complete all 3 doors before continuing to letters.")

            is_a = s_row["slot"] == "a"
            a_want = bool(s_row["a_want_continue"]) or is_a
            b_want = bool(s_row["b_want_continue"]) or (not is_a)

            if a_want and b_want:
                cur.execute(
                    """
                    SELECT user_id, content
                    FROM blind_door_answers
                    WHERE session_id = %(sid)s AND round_no = 3 AND status = 'published'
                    """,
                    {"sid": session_id},
                )
                r3_map = {r["user_id"]: r["content"] for r in cur.fetchall()}
                user_a = s_row["user_a"]
                user_b = s_row["user_b"]
                anchor_text = r3_map.get(user_a) or "Tiếp nối cuộc trò chuyện từ 3 Cánh Cửa đêm nay."
                first_msg_text = r3_map.get(user_b) or "Mình cũng muốn tiếp tục viết thư chậm với bạn."

                # Private anonymous anchor post (never embedded or surfaced in bottles/similar/posts-mine).
                cur.execute(
                    """
                    INSERT INTO posts (
                        user_id, type, content, is_anonymous, is_door_anchor,
                        status, published_at, created_at
                    )
                    VALUES (
                        %(ua)s, 'letter', %(content)s, true, true,
                        'published', %(now)s, %(now)s
                    )
                    RETURNING id
                    """,
                    {"ua": user_a, "content": anchor_text, "now": now},
                )
                anchor_post_id = cur.fetchone()["id"]

                expires_at = now + timedelta(days=settings.thread_idle_ttl_days)
                cur.execute(
                    """
                    INSERT INTO letter_threads (
                        post_id, initiator_id, author_id, status, max_letters,
                        accepted_at, expires_at, created_at, thread_kind
                    )
                    VALUES (
                        %(pid)s, %(ub)s, %(ua)s, 'active', %(max_letters)s,
                        %(now)s, %(exp)s, %(now)s, 'blind_doors'
                    )
                    RETURNING id
                    """,
                    {
                        "pid": anchor_post_id,
                        "ub": user_b,
                        "ua": user_a,
                        "max_letters": settings.thread_max_letters,
                        "now": now,
                        "exp": expires_at,
                    },
                )
                thread_id = cur.fetchone()["id"]

                cur.execute(
                    """
                    INSERT INTO letter_messages (
                        thread_id, sender_id, seq, content, status, risk_level,
                        deliver_at, delivered_at, created_at
                    )
                    VALUES (
                        %(tid)s, %(ub)s, 1, %(content)s, 'delivered', 'none',
                        %(now)s, %(now)s, %(now)s
                    )
                    """,
                    {"tid": thread_id, "ub": user_b, "content": first_msg_text, "now": now},
                )
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET status = 'converted',
                        a_want_continue = true,
                        b_want_continue = true,
                        converted_thread_id = %(tid)s,
                        updated_at = %(now)s
                    WHERE id = %(sid)s
                    """,
                    {"tid": thread_id, "now": now, "sid": session_id},
                )
                result = ContinueDoorResponse(
                    status=BlindDoorStatus.converted,
                    converted=True,
                    my_want_continue=True,
                    partner_want_continue=True,
                    converted_thread_id=thread_id,
                )
            else:
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET a_want_continue = %(aw)s,
                        b_want_continue = %(bw)s,
                        updated_at = %(now)s
                    WHERE id = %(sid)s
                    """,
                    {"aw": a_want, "bw": b_want, "now": now, "sid": session_id},
                )
                result = ContinueDoorResponse(
                    status=BlindDoorStatus.completed,
                    converted=False,
                    my_want_continue=True,
                    partner_want_continue=False,
                    converted_thread_id=None,
                )
        conn.commit()
    return result


@router.post(
    "/doors/{session_id}/close",
    status_code=204,
    summary="Gently close a 3 Blind Doors session",
    responses=error_responses(401, 403, 404, 429),
)
def close_door_session(
    session_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            s_row = policy.authorize_door_participant(cur, actor, session_id, for_update=True)
            if s_row["status"] in ("waiting_match", "active", "completed"):
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET status = 'closed', updated_at = %(now)s
                    WHERE id = %(sid)s
                    """,
                    {"now": now, "sid": session_id},
                )
        conn.commit()
    return Response(status_code=204)


@router.post(
    "/doors/{session_id}/block",
    status_code=204,
    summary="Anonymously block the stranger in a 3 Blind Doors session",
    responses=error_responses(401, 403, 404, 429),
)
def block_door_partner(
    session_id: UUID,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    now = request.app.state.clock.now()
    with db.connection() as conn:
        with conn.cursor() as cur:
            s_row = policy.authorize_door_participant(cur, actor, session_id, for_update=True)
            partner_id = s_row["partner_id"]
            if partner_id is None:
                cur.execute(
                    "UPDATE blind_door_sessions SET status = 'closed', updated_at = %(now)s WHERE id = %(sid)s",
                    {"now": now, "sid": session_id},
                )
            else:
                cur.execute(
                    """
                    INSERT INTO blocks (blocker_id, blocked_id)
                    VALUES (%(blocker)s, %(blocked)s)
                    ON CONFLICT (blocker_id, blocked_id) DO NOTHING
                    """,
                    {"blocker": actor.user_id, "blocked": partner_id},
                )
                cur.execute(
                    """
                    UPDATE blind_door_sessions
                    SET status = 'blocked', updated_at = %(now)s
                    WHERE status IN ('waiting_match', 'active', 'completed')
                      AND (
                          (user_a = %(u1)s AND user_b = %(u2)s)
                          OR (user_a = %(u2)s AND user_b = %(u1)s)
                      )
                    """,
                    {"u1": actor.user_id, "u2": partner_id, "now": now},
                )
                cur.execute(
                    """
                    UPDATE letter_messages
                    SET status = 'cancelled'
                    WHERE status IN ('pending', 'scheduled', 'in_review')
                      AND thread_id IN (
                          SELECT id FROM letter_threads
                          WHERE status IN ('pending', 'active')
                            AND (
                                (initiator_id = %(u1)s AND author_id = %(u2)s)
                                OR (initiator_id = %(u2)s AND author_id = %(u1)s)
                            )
                      )
                    """,
                    {"u1": actor.user_id, "u2": partner_id},
                )
                cur.execute(
                    """
                    UPDATE letter_threads
                    SET status = 'blocked', closed_at = %(now)s, closed_by = %(u1)s
                    WHERE status IN ('pending', 'active')
                      AND (
                          (initiator_id = %(u1)s AND author_id = %(u2)s)
                          OR (initiator_id = %(u2)s AND author_id = %(u1)s)
                      )
                    """,
                    {"u1": actor.user_id, "u2": partner_id, "now": now},
                )
        conn.commit()
    return Response(status_code=204)


@router.post(
    "/doors/{session_id}/report",
    status_code=201,
    response_model=ReportCreatedResponse,
    summary="Anonymously report the stranger in a 3 Blind Doors session and leave the journey safely",
    responses=error_responses(400, 401, 403, 404, 429),
)
def report_door_partner(
    session_id: UUID,
    body: ReportDoorRequest,
    request: Request,
    actor: Annotated[Actor, Depends(require_active_member_write)],
    policy: Annotated[PolicyService, Depends(get_policy)],
    db: Annotated[Database, Depends(get_db)],
    rate_limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
) -> ReportCreatedResponse:
    rate_limiter.check(f"report_create:{actor.user_id}", *RATE_LIMIT_REPORT_CREATE)
    now = request.app.state.clock.now()

    with db.connection() as conn:
        with conn.cursor() as cur:
            s_row = policy.authorize_door_participant(cur, actor, session_id, for_update=True)
            partner_id = s_row["partner_id"]
            if partner_id is None:
                raise AppError(404, ErrorCode.NOT_FOUND, "Resource not found.")

            cur.execute(
                """
                SELECT id FROM reports
                WHERE reporter_id = %(rid)s AND target_user_id = %(tid)s
                """,
                {"rid": actor.user_id, "tid": partner_id},
            )
            existing = cur.fetchone()
            if existing is not None:
                report_id = existing["id"]
            else:
                detail_text = f"[3_blind_doors:{session_id}] {(body.detail or '').strip()}".strip()[:1000]
                cur.execute(
                    """
                    INSERT INTO reports (reporter_id, target_user_id, reason, detail)
                    VALUES (%(rid)s, %(tid)s, %(reason)s::report_reason, %(detail)s)
                    RETURNING id
                    """,
                    {
                        "rid": actor.user_id,
                        "tid": partner_id,
                        "reason": body.reason,
                        "detail": detail_text,
                    },
                )
                report_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO moderation_cases (source, report_id, target_user_id, priority)
                    VALUES ('user_report', %(rep_id)s, %(tid)s, %(prio)s)
                    """,
                    {
                        "rep_id": report_id,
                        "tid": partner_id,
                        "prio": _REPORT_PRIORITY.get(body.reason, 1),
                    },
                )

            cur.execute(
                """
                UPDATE blind_door_sessions
                SET status = 'closed', updated_at = %(now)s
                WHERE id = %(sid)s AND status IN ('waiting_match', 'active', 'completed')
                """,
                {"now": now, "sid": session_id},
            )
        conn.commit()
    return ReportCreatedResponse(id=report_id)

