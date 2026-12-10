/**
 * Centralized warm, non-judgmental Vietnamese copy, status labels, and formatters.
 * Privacy & UX design rules:
 * - Never reveals moderation reasons or who blocked whom.
 * - Anonymous authors are always displayed as "Một người lạ".
 * - All error handling branches strictly on `error.code`, never `error.message`.
 */

export const TERMS_VERSION = "v1-beta";

export const ANONYMOUS_LABEL = "Một người lạ";

export const POST_TYPE_LABELS: Record<string, string> = {
  story: "Câu chuyện",
  letter: "Lá thư chưa gửi",
};

export const RESONANCE_MOODS: ReadonlyArray<{
  kind: "me_too" | "warm_hug" | "thank_you";
  label: string;
  symbol: string;
}> = [
  { kind: "me_too", label: "Mình cũng từng vậy", symbol: "✦" },
  { kind: "warm_hug", label: "Ôm bạn một cái", symbol: "♡" },
  { kind: "thank_you", label: "Cảm ơn vì đã nói ra", symbol: "❀" },
];

export const RESONANCE_KIND_LABELS: Record<string, string> = {
  me_too: "Mình cũng từng vậy",
  warm_hug: "Ôm bạn một cái",
  thank_you: "Cảm ơn vì đã nói ra",
};

/** Section 4 — Bài của mình: friendly status wording (crisis omits punitive status label). */
export const POST_STATUS_LABELS: Record<string, string | null> = {
  pending: "Đang tiếp nhận",
  in_review: "Đang được xem xét",
  published: "Đã đăng",
  crisis: null,
  rejected: "Bài này chưa thể đăng",
  removed: "Đã xóa",
};

/** Section 4 — Thư của mình: friendly status wording. */
export const MESSAGE_STATUS_LABELS: Record<string, string> = {
  pending: "Đang trên đường",
  scheduled: "Đang trên đường",
  in_review: "Đang được xem xét trước khi gửi đi",
  delivered: "Đã đến nơi",
  rejected: "Thư này chưa thể gửi đi",
  cancelled: "Thư không được gửi vì cuộc trao đổi đã kết thúc",
};

export const THREAD_STATUS_LABELS: Record<string, string> = {
  pending: "Đang chờ phản hồi",
  active: "Đang trao đổi",
  declined: "Đã kết thúc",
  closed: "Đã kết thúc",
  blocked: "Đã kết thúc",
};

export const THREAD_KIND_LABELS: Record<string, string> = {
  standard: "",
  unsent_proxy: "Hồi âm hộ thư thất lạc",
  blind_doors: "Tiếp nối từ 3 Cánh Cửa",
};

export const UNSENT_RECIPIENT_OPTIONS: ReadonlyArray<{
  key:
    | "ex_lover"
    | "parents"
    | "past_self"
    | "lost_friend"
    | "departed"
    | "unspoken_sorry"
    | "unspoken_thanks"
    | "someone_far";
  label: string;
  placeholder: string;
}> = [
  { key: "ex_lover", label: "Gửi người yêu cũ", placeholder: "Điều bạn từng muốn nói lần cuối nhưng thôi..." },
  { key: "parents", label: "Gửi bố / mẹ", placeholder: "Những điều thương nhưng ngoài đời khó mở lời..." },
  { key: "past_self", label: "Gửi chính mình năm xưa", placeholder: "Nếu gặp lại bản thân vài năm trước, bạn sẽ nói gì?" },
  { key: "lost_friend", label: "Gửi người bạn đã xa", placeholder: "Một tình bạn từng rất thân rồi lặng lẽ thưa dần..." },
  { key: "departed", label: "Gửi người đã đi xa", placeholder: "Những dòng còn dang dở gửi lên bầu trời đêm..." },
  { key: "unspoken_sorry", label: "Lời xin lỗi chưa kịp nói", placeholder: "Một điều áy náy bạn vẫn giữ đến tận hôm nay..." },
  { key: "unspoken_thanks", label: "Lời cảm ơn chưa từng gửi", placeholder: "Một lòng biết ơn nhỏ bạn chưa có dịp bày tỏ..." },
  { key: "someone_far", label: "Gửi một người ở rất xa", placeholder: "Một cái tên không còn chung múi giờ hay chung con đường..." },
];

export const NIGHT_MOOD_COLORS: Record<string, string> = {
  sleepless: "#e0ad67",
  adrift: "#9eb4d6",
  overwhelmed: "#df9090",
  nostalgic: "#c4a3d8",
  quiet_hope: "#8cb69e",
  need_listener: "#e8c48d",
};

export const DOOR_STATUS_LABELS: Record<string, string> = {
  waiting_match: "Đang chờ người cùng tâm trạng",
  active: "Đang mở cánh cửa",
  completed: "Đã đi qua cả 3 cánh cửa",
  converted: "Đã nối sang Hộp thư",
  closed: "Đã khép lại",
  blocked: "Đã khép lại",
  expired: "Đã hết hạn",
};

export function formatCountdown(totalSeconds: number): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  return [hrs, mins, secs].map((n) => String(n).padStart(2, "0")).join(":");
}

export const REPORT_REASON_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "self_harm", label: "Có dấu hiệu tự làm tổn thương hoặc khủng hoảng" },
  { value: "privacy_leak", label: "Lộ thông tin cá nhân hoặc cách liên lạc" },
  { value: "harassment", label: "Quấy rối hoặc gây khó chịu" },
  { value: "hate", label: "Ngôn từ thù ghét hoặc xúc phạm" },
  { value: "sexual_content", label: "Nội dung tình dục không phù hợp" },
  { value: "minor_safety", label: "Liên quan đến an toàn trẻ vị thành niên" },
  { value: "underage_user", label: "Nghi ngờ người dùng chưa đủ 18 tuổi" },
  { value: "spam", label: "Quảng cáo, rác hoặc lừa đảo" },
  { value: "other", label: "Lý do khác" },
];

export function formatRetryWait(retryAfterSeconds?: number | null): string {
  if (!retryAfterSeconds || retryAfterSeconds <= 0) {
    return "vài phút";
  }
  const minutes = Math.max(1, Math.ceil(retryAfterSeconds / 60));
  if (minutes >= 60) {
    const hours = Math.ceil(minutes / 60);
    return `${hours} giờ`;
  }
  return `${minutes} phút`;
}

export function extractErrorField(details: unknown): string | null {
  if (!details) return null;
  if (typeof details === "object" && !Array.isArray(details)) {
    const f = (details as Record<string, unknown>).field;
    if (typeof f === "string" && f.trim()) return f.trim();
  }
  if (Array.isArray(details) && details.length > 0) {
    const first = details[0] as Record<string, unknown> | undefined;
    const loc = first?.loc;
    if (Array.isArray(loc) && loc.length > 0) {
      const last = loc[loc.length - 1];
      if (typeof last === "string") return last;
    }
  }
  return null;
}

/** Section 5 — Map error.code (NEVER error.message) to calm Vietnamese user copy. */
export function mapErrorCodeToMessage(
  code: string | null | undefined,
  opts?: { details?: unknown; retryAfterSeconds?: number | null; context?: "post" | "thread" | "message" | "register" | "login" | "general" }
): string {
  const field = extractErrorField(opts?.details);
  switch (code) {
    case "UNAUTHENTICATED":
      return "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.";
    case "INVALID_CREDENTIALS":
      return "Email hoặc mật khẩu không đúng.";
    case "ACCOUNT_RESTRICTED":
      return "Tài khoản của bạn đang tạm dừng. Hãy liên hệ người vận hành nếu cần hỗ trợ.";
    case "EMAIL_NOT_VERIFIED":
      return "Tài khoản của bạn đang chờ người vận hành xác nhận.";
    case "AGE_NOT_CONFIRMED":
      return "AFTERHOURS chỉ dành cho người từ 18 tuổi trở lên. Vui lòng đánh dấu xác nhận độ tuổi.";
    case "EMAIL_TAKEN":
      return "Email này đã được sử dụng cho một tài khoản khác.";
    case "NICKNAME_TAKEN":
      return "Tên gọi này đã có người dùng. Hãy chọn một tên gọi khác.";
    case "TOKEN_INVALID_OR_EXPIRED":
      return "Mã xác nhận không hợp lệ hoặc đã hết hạn. Vui lòng liên hệ người vận hành nếu cần mã mới.";
    case "POST_NOT_PUBLISHED":
      return "Bài của bạn chưa được duyệt nên chưa có gợi ý.";
    case "POST_ALREADY_REMOVED":
      return "Bài viết này đã được xóa trước đó.";
    case "ALREADY_RESONATED":
      return "Bạn đã gửi đồng cảm cho bài viết này rồi.";
    case "CANNOT_REPLY_OWN_POST":
      return "Bạn không thể viết thư hồi đáp cho chính bài viết của mình.";
    case "CANNOT_RESONATE_OWN_POST":
      return "Bạn không thể bấm đồng cảm với bài viết của chính mình.";
    case "THREAD_EXISTS":
      return "Bạn đã viết thư cho bài này rồi.";
    case "THREAD_NOT_PENDING":
      return "Cuộc trao đổi này không còn ở trạng thái chờ phản hồi.";
    case "FIRST_LETTER_NOT_DELIVERED":
      return "Lá thư đầu tiên vẫn đang trên đường đến.";
    case "THREAD_NOT_OPEN":
      return "Cuộc trao đổi này đã kết thúc.";
    case "MESSAGE_IN_FLIGHT":
      return "Thư của bạn đang trên đường. Bạn có thể viết tiếp khi thư đã đến nơi.";
    case "THREAD_LIMIT_REACHED":
      return "Cuộc trao đổi đã đủ số lá thư.";
    case "ACTION_NOT_ALLOWED":
      return "Không thể thực hiện hành động này.";
    case "NOT_FOUND":
      return "Không tìm thấy nội dung này.";
    case "RATE_LIMITED": {
      if (opts?.context === "post") {
        return `Hôm nay bạn đã viết khá nhiều. Hãy quay lại vào ngày mai (hoặc thử lại sau ${formatRetryWait(opts?.retryAfterSeconds)}).`;
      }
      return `Bạn thao tác hơi nhanh. Hãy thử lại sau ${formatRetryWait(opts?.retryAfterSeconds)}.`;
    }
    case "VALIDATION_ERROR": {
      if (
        opts?.details &&
        typeof opts.details === "object" &&
        !Array.isArray(opts.details) &&
        Array.isArray((opts.details as Record<string, unknown>).rule_categories)
      ) {
        return "Nội dung có chứa thông tin liên hệ (SĐT, email, mạng xã hội) hoặc đường dẫn chưa phù hợp. Bạn hãy chỉnh lại để tiếp tục nhé.";
      }
      if (field === "invite_code") {
        return "Mã mời không hợp lệ hoặc không còn dùng được.";
      }
      if (field === "email") {
        return "Địa chỉ email chưa đúng định dạng.";
      }
      if (field === "password" || field === "new_password") {
        return "Mật khẩu cần có ít nhất 10 ký tự.";
      }
      if (field === "nickname") {
        return "Tên gọi cần dài từ 3 đến 30 ký tự.";
      }
      if (field === "content") {
        return "Vui lòng kiểm tra lại độ dài nội dung bạn vừa viết.";
      }
      return "Thông tin nhập vào chưa hợp lệ. Vui lòng kiểm tra lại.";
    }
    case "NETWORK_ERROR":
      return "Không thể kết nối tới máy chủ. Vui lòng kiểm tra mạng và thử lại.";
    default:
      return "Đã có sự cố tạm thời xảy ra. Bạn có thể thử lại sau ít phút.";
  }
}

export function formatLocalDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function formatLocalDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }).format(date);
}

export function makeExcerpt(content: string, maxLen = 190): string {
  const compact = content.replace(/\s+/g, " ").trim();
  if (compact.length <= maxLen) return compact;
  return `${compact.slice(0, maxLen - 1).trimEnd()}…`;
}

export function displayAuthorName(author: { nickname: string } | null | undefined): string {
  return author?.nickname ? author.nickname : ANONYMOUS_LABEL;
}

