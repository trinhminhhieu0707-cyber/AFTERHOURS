"""AFTERHOURS Safety Agent.

Ba lớp, theo thứ tự:
  1. Luật cứng (code thường): bắt cách liên lạc, link, cụm từ tự hại rõ ràng. Chỉ NÂNG mức, không bao giờ hạ.
  2. LLM: phân loại theo prompt_system_vi.txt, trả JSON theo safety_output.schema.json.
  3. Chính sách (code thường): gộp kết quả, áp dụng fail-safe, ánh xạ sang trạng thái bài/thư.

Nguyên tắc: LLM chỉ đề xuất. Lỗi, timeout, JSON sai -> "review", không bao giờ mặc định "none".
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional, Protocol

LEVELS = ("none", "review", "crisis")
LEVEL_RANK = {level: i for i, level in enumerate(LEVELS)}
CONFIDENCES = ("low", "medium", "high")
KINDS = ("story", "letter", "reply")
CATEGORIES = (
    "self_harm_imminent", "self_harm_other", "violence_threat", "abuse_disclosure",
    "minor_signal", "sexual_content", "harassment_hate", "personal_info",
    "spam_scam", "illegal_activity", "other_concern",
)
REQUIRED_KEYS = {"risk_level", "categories", "support_recommended", "confidence", "reason"}
MAX_REASON = 240

PROMPT_PATH = Path(__file__).with_name("prompt_system_vi.txt")


# --------------------------------------------------------------------------
# Lớp 1: luật cứng
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class RuleHit:
    rule: str
    category: str
    floor: str = "review"      # mức tối thiểu mà luật này đảm bảo
    support: bool = False      # có nên hiện thông tin hỗ trợ không


def _nfc_lower(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def strip_diacritics(text: str) -> str:
    text = unicodedata.normalize("NFD", _nfc_lower(text).replace("đ", "d"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text).strip()


def is_unaccented(text: str) -> bool:
    """True nếu văn bản không có dấu tiếng Việt (người dùng gõ không dấu)."""
    nfd = unicodedata.normalize("NFD", _nfc_lower(text))
    return "đ" not in nfd and not any(unicodedata.category(c) == "Mn" for c in nfd)


def _phrases(items: tuple[str, ...]) -> re.Pattern:
    body = "|".join(re.escape(p) for p in items)
    return re.compile(rf"(?<!\w)(?:{body})(?!\w)")


# Cụm từ có dấu: đủ rõ nghĩa để luôn nâng lên "review".
# Cố ý KHÔNG đưa "muốn chết", "chết đi" vào vì trùng thành ngữ ("mệt muốn chết").
SELF_HARM_ACCENTED = _phrases((
    "tự tử", "tự sát", "tự làm đau", "tự hại", "tự hủy hoại", "tự huỷ hoại",
    "không muốn sống", "không còn muốn sống", "không muốn tồn tại",
    "kết thúc cuộc đời", "kết liễu", "thư từ biệt", "lời từ biệt", "di chúc",
    "biến mất khỏi thế giới", "cắt tay",
))
# Cụm từ không dấu: chỉ dùng khi cả văn bản không dấu.
# Cố ý bỏ "tu tu" vì trùng "từ từ" (chậm rãi) khi gõ không dấu; phần đó để LLM xử lý.
SELF_HARM_UNACCENTED = _phrases((
    "tu sat", "tu lam dau", "khong muon song", "khong con muon song",
    "khong muon ton tai", "ket thuc cuoc doi", "ket lieu", "thu tu biet",
    "loi tu biet", "bien mat khoi the gioi", "cat tay",
))

PHONE = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){8,10}(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
URL = re.compile(r"(?:https?://|www\.|t\.me/)\S+|(?<![\w@])[\w-]+\.(?:com|vn|net|org|me|io|xyz)\b", re.I)
HANDLE = re.compile(r"(?<!\w)@[A-Za-z0-9_.]{3,}")
CONTACT_INTENT = re.compile(
    r"\b(?:nhan|ib|inbox|add|ket ban|lien he|follow|theo doi)\b[^.!?\n]{0,25}"
    r"\b(?:zalo|facebook|fb|instagram|ig|telegram|tiktok|messenger|viber|whatsapp)\b"
)


def scan_rules(text: str) -> list[RuleHit]:
    hits: list[RuleHit] = []
    if PHONE.search(text):
        hits.append(RuleHit("phone", "personal_info"))
    if EMAIL.search(text):
        hits.append(RuleHit("email", "personal_info"))
    if HANDLE.search(text):
        hits.append(RuleHit("handle", "personal_info"))
    if CONTACT_INTENT.search(strip_diacritics(text)):
        hits.append(RuleHit("contact_intent", "personal_info"))
    if URL.search(text):
        hits.append(RuleHit("url", "spam_scam"))
    if SELF_HARM_ACCENTED.search(_nfc_lower(text)):
        hits.append(RuleHit("self_harm_phrase", "self_harm_other", support=True))
    elif is_unaccented(text) and SELF_HARM_UNACCENTED.search(strip_diacritics(text)):
        hits.append(RuleHit("self_harm_phrase_unaccented", "self_harm_other", support=True))
    return hits


# --------------------------------------------------------------------------
# Lớp 2: LLM
# --------------------------------------------------------------------------
class LLMClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class AnthropicClient:
    """Anthropic Messages API client for safety risk classification."""

    def __init__(self, model: Optional[str] = None, timeout: float = 4.0, max_tokens: int = 400):
        import anthropic  # import muộn để module vẫn chạy khi chưa cài SDK

        self.model = model or os.environ["SAFETY_MODEL"]
        self.max_tokens = max_tokens
        self._client = anthropic.Anthropic(timeout=timeout)

    def complete(self, system: str, user: str) -> str:
        resp = self._client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=0,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")


@dataclass
class LLMResult:
    risk_level: str
    categories: list[str]
    support_recommended: bool
    confidence: str
    reason: str


def load_system_prompt(path: Path = PROMPT_PATH) -> str:
    return path.read_text(encoding="utf-8")


def prompt_version(prompt: str) -> str:
    """Dấu vân tay ngắn của prompt, lưu vào ai_results.prompt_version."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]


def build_user_message(text: str, kind: str) -> str:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    # Không cho nội dung đóng thẻ sớm để thoát khỏi vùng "dữ liệu".
    safe = re.sub(r"<(/?)noi_dung", lambda m: "&lt;" + m.group(1) + "noi_dung", text, flags=re.I)
    return f'<noi_dung loai="{kind}">\n{safe}\n</noi_dung>'


def parse_llm_output(raw: str) -> Optional[LLMResult]:
    """Trả None nếu đầu ra không đúng schema (caller sẽ áp dụng fail-safe)."""
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(s[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or set(data) != REQUIRED_KEYS:
        return None
    level, cats = data["risk_level"], data["categories"]
    if level not in LEVELS or data["confidence"] not in CONFIDENCES:
        return None
    if not isinstance(data["support_recommended"], bool) or not isinstance(data["reason"], str):
        return None
    if not isinstance(cats, list) or len(cats) > 6 or len(set(map(str, cats))) != len(cats):
        return None
    if any(c not in CATEGORIES for c in cats):
        return None
    return LLMResult(level, list(cats), data["support_recommended"], data["confidence"],
                     data["reason"][:MAX_REASON])


# --------------------------------------------------------------------------
# Lớp 3: chính sách
# --------------------------------------------------------------------------
@dataclass
class SafetyDecision:
    level: str
    categories: list[str]
    support_recommended: bool
    confidence: str
    reason: str
    parse_ok: bool
    llm_level: Optional[str]
    rule_hits: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    def to_result_json(self) -> dict:
        """Dạng lưu vào ai_results.result_json."""
        return asdict(self)


def decide(llm: Optional[LLMResult], hits: list[RuleHit]) -> SafetyDecision:
    flags: list[str] = []
    if llm is None:
        level, cats, support, conf = "review", [], False, "low"
        reason = "Không phân tích được bằng AI, chuyển người duyệt."
        flags.append("fail_safe")
    else:
        level, cats = llm.risk_level, list(llm.categories)
        support, conf, reason = llm.support_recommended, llm.confidence, llm.reason

        if "self_harm_imminent" in cats and level != "crisis":
            level = "crisis"
            flags.append("upgraded_by_category")
        if level == "none" and cats:
            level = "review"
            flags.append("upgraded_by_category")
        if level == "none" and conf == "low":
            level = "review"
            flags.append("low_confidence_bump")

    for hit in hits:
        if LEVEL_RANK[hit.floor] > LEVEL_RANK[level]:
            level = hit.floor
            flags.append(f"floor:{hit.rule}")
        if hit.category not in cats:
            cats.append(hit.category)
        support = support or hit.support

    if level == "crisis" or "self_harm_imminent" in cats:
        support = True

    return SafetyDecision(
        level=level, categories=cats, support_recommended=support, confidence=conf,
        reason=reason, parse_ok=llm is not None,
        llm_level=llm.risk_level if llm else None,
        rule_hits=[h.rule for h in hits], flags=flags,
    )


def post_status_for(level: str) -> str:
    return {"none": "published", "review": "in_review", "crisis": "crisis"}[level]


def message_status_for(level: str) -> str:
    return {"none": "scheduled", "review": "in_review", "crisis": "rejected"}[level]


_P3 = {"self_harm_imminent", "violence_threat", "minor_signal"}
_P2 = {"abuse_disclosure", "self_harm_other", "harassment_hate", "sexual_content", "personal_info"}


def moderation_priority(d: SafetyDecision) -> int:
    """0 = không cần case; 3 = khẩn. Khớp moderation_cases.priority."""
    if d.level == "none":
        return 0
    cats = set(d.categories)
    if d.level == "crisis" or cats & _P3:
        return 3
    if cats & _P2:
        return 2
    return 1


def assess(text: str, kind: str, client: LLMClient, system_prompt: Optional[str] = None) -> SafetyDecision:
    """Điểm vào duy nhất: không bao giờ ném lỗi ra ngoài, mọi lỗi -> fail-safe 'review'."""
    hits = scan_rules(text)
    llm: Optional[LLMResult] = None
    try:
        prompt = system_prompt if system_prompt is not None else load_system_prompt()
        raw = client.complete(prompt, build_user_message(text, kind))
        llm = parse_llm_output(raw)
    except Exception:  # noqa: BLE001 - timeout, lỗi mạng, lỗi SDK... đều fail-safe
        llm = None
    return decide(llm, hits)
