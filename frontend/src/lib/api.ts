import type { components } from "./api-types";

export type Schemas = components["schemas"];
export type ErrorCode = Schemas["ErrorCode"];
export type ErrorResponse = Schemas["ErrorResponse"];
export type MeResponse = Schemas["MeResponse"];
export type AuthUserResponse = Schemas["AuthUserResponse"];
export type DemoStatusResponse = Schemas["DemoStatusResponse"];
export type RegisterRequest = Schemas["RegisterRequest"];
export type LoginRequest = Schemas["LoginRequest"];
export type ResetPasswordRequest = Schemas["ResetPasswordRequest"];
export type ProfileResponse = Schemas["ProfileResponse"];
export type UpdateProfileRequest = Schemas["UpdateProfileRequest"];
export type TopicItem = Schemas["TopicItem"];
export type TopicListResponse = Schemas["TopicListResponse"];
export type SupportResourceItem = Schemas["SupportResourceItem"];
export type SupportResourcesResponse = Schemas["SupportResourcesResponse"];
export type PostType = Schemas["PostType"];
export type PostStatus = Schemas["PostStatus"];
export type ResonanceKind = Schemas["ResonanceKind"];
export type UnsentRecipientTag = Schemas["UnsentRecipientTag"];
export type CreatePostRequest = Schemas["CreatePostRequest"];
export type PostOwnerResponse = Schemas["PostOwnerResponse"];
export type PostPublicResponse = Schemas["PostPublicResponse"];
export type PostMineItem = Schemas["PostMineItem"];
export type PostMineListResponse = Schemas["PostMineListResponse"];
export type SimilarStoriesResponse = Schemas["SimilarStoriesResponse"];
export type SimilarStoryItem = Schemas["SimilarStoryItem"];
export type ResonanceCreatedResponse = Schemas["ResonanceCreatedResponse"];
export type ImpressionFeedbackValue = Schemas["ImpressionFeedbackValue"];
export type ThreadStatus = Schemas["ThreadStatus"];
export type MessageStatus = Schemas["MessageStatus"];
export type ThreadCreatedResponse = Schemas["ThreadCreatedResponse"];
export type ThreadListItem = Schemas["ThreadListItem"];
export type ThreadListResponse = Schemas["ThreadListResponse"];
export type ThreadDetailResponse = Schemas["ThreadDetailResponse"];
export type ThreadMessageItem = Schemas["ThreadMessageItem"];
export type ThreadStatusResponse = Schemas["ThreadStatusResponse"];
export type ThreadExtendResponse = Schemas["ThreadExtendResponse"];
export type LetterMessageCreatedResponse = Schemas["LetterMessageCreatedResponse"];
export type NightlyPromptResponse = Schemas["NightlyPromptResponse"];
export type DailyBottleResponse = Schemas["DailyBottleResponse"];
export type CreateTimeCapsuleRequest = Schemas["CreateTimeCapsuleRequest"];
export type TimeCapsuleSummary = Schemas["TimeCapsuleSummary"];
export type TimeCapsuleListResponse = Schemas["TimeCapsuleListResponse"];
export type TimeCapsuleDetailResponse = Schemas["TimeCapsuleDetailResponse"];
export type NightMood = Schemas["NightMood"];
export type NightMoodOption = Schemas["NightMoodOption"];
export type NightStatusResponse = Schemas["NightStatusResponse"];
export type NightGlowResponse = Schemas["NightGlowResponse"];
export type NightTicketResponse = Schemas["NightTicketResponse"];
export type UnsentRecipientOption = Schemas["UnsentRecipientOption"];
export type UnsentTodayResponse = Schemas["UnsentTodayResponse"];
export type PickUnsentResponse = Schemas["PickUnsentResponse"];
export type BlindDoorStatus = Schemas["BlindDoorStatus"];
export type DoorRoundView = Schemas["DoorRoundView"];
export type DoorSessionSummary = Schemas["DoorSessionSummary"];
export type DoorLobbyJourneyPreview = Schemas["DoorLobbyJourneyPreview"];
export type DoorListResponse = Schemas["DoorListResponse"];
export type DoorSessionDetailResponse = Schemas["DoorSessionDetailResponse"];
export type EnterDoorResponse = Schemas["EnterDoorResponse"];
export type SubmitDoorAnswerResponse = Schemas["SubmitDoorAnswerResponse"];
export type ContinueDoorResponse = Schemas["ContinueDoorResponse"];
export type ReportDoorRequest = Schemas["ReportDoorRequest"];
export type ReportTargetType = Schemas["ReportTargetType"];
export type ReportReason = Schemas["ReportReason"];
export type ReportCreatedResponse = Schemas["ReportCreatedResponse"];
export type SessionItem = Schemas["SessionItem"];
export type SessionListResponse = Schemas["SessionListResponse"];
export type AcceptedResponse = Schemas["AcceptedResponse"];

export type PostDetail = PostOwnerResponse | PostPublicResponse;

export function isOwnerPost(post: PostDetail): post is PostOwnerResponse {
  return "status" in post;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;

  constructor(params: {
    status: number;
    code: string;
    message?: string;
    details?: unknown;
    requestId?: string | null;
    retryAfterSeconds?: number | null;
  }) {
    super(params.message || params.code);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.details = params.details ?? null;
    this.requestId = params.requestId ?? null;
    this.retryAfterSeconds = params.retryAfterSeconds ?? null;
  }
}

const PUBLIC_NO_CSRF_PATHS = new Set([
  "/api/v1/auth/register",
  "/api/v1/auth/login",
  "/api/v1/auth/demo-login",
  "/api/v1/auth/verify-email",
  "/api/v1/auth/forgot-password",
  "/api/v1/auth/reset-password",
]);

let memoryCsrfToken: string | null = null;

export function clearMemoryCsrfToken(): void {
  memoryCsrfToken = null;
}

export function readCsrfCookie(): string | null {
  if (typeof document === "undefined") return memoryCsrfToken;
  const pairs = document.cookie ? document.cookie.split(";") : [];
  for (const pair of pairs) {
    const idx = pair.indexOf("=");
    if (idx === -1) continue;
    const key = pair.slice(0, idx).trim();
    if (key === "ah_csrf") {
      const value = decodeURIComponent(pair.slice(idx + 1).trim());
      if (value) return value;
    }
  }
  return memoryCsrfToken;
}

function parseRetryAfter(headerVal: string | null): number | null {
  if (!headerVal) return null;
  const asInt = Number.parseInt(headerVal, 10);
  if (!Number.isNaN(asInt) && asInt > 0) return asInt;
  const asDate = Date.parse(headerVal);
  if (!Number.isNaN(asDate)) {
    const diff = Math.ceil((asDate - Date.now()) / 1000);
    return diff > 0 ? diff : 1;
  }
  return null;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  idempotencyKey?: string;
  signal?: AbortSignal;
}

export async function apiRequest<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {
    Accept: "application/json",
  };

  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const isWrite = method === "POST" || method === "PATCH" || method === "DELETE";
  if (isWrite && !PUBLIC_NO_CSRF_PATHS.has(path)) {
    const csrf = readCsrfCookie();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }
  }

  if (options.idempotencyKey) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      credentials: "include",
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });
  } catch {
    throw new ApiError({ status: 0, code: "NETWORK_ERROR" });
  }

  const headerCsrf = res.headers.get("X-CSRF-Token");
  if (headerCsrf) {
    memoryCsrfToken = headerCsrf;
  }

  const headerReqId = res.headers.get("X-Request-Id");
  const retryAfterSeconds = parseRetryAfter(res.headers.get("Retry-After"));

  if (!res.ok) {
    let parsedError: ErrorResponse["error"] | null = null;
    try {
      const json = (await res.json()) as Partial<ErrorResponse>;
      if (json && typeof json === "object" && json.error) {
        parsedError = json.error;
      }
    } catch {
      // Non-JSON error body
    }

    throw new ApiError({
      status: res.status,
      code: parsedError?.code || (res.status >= 500 ? "INTERNAL_ERROR" : "VALIDATION_ERROR"),
      message: parsedError?.message,
      details: parsedError?.details,
      requestId: parsedError?.request_id || headerReqId,
      retryAfterSeconds,
    });
  }

  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  if (!text) return undefined as T;
  return JSON.parse(text) as T;
}

export const api = {
  // Auth
  getMe: () => apiRequest<MeResponse>("/api/v1/auth/me"),
  register: (payload: RegisterRequest) =>
    apiRequest<AuthUserResponse>("/api/v1/auth/register", { method: "POST", body: payload }),
  login: (payload: LoginRequest) =>
    apiRequest<AuthUserResponse>("/api/v1/auth/login", { method: "POST", body: payload }),
  getDemoStatus: () => apiRequest<DemoStatusResponse>("/api/v1/auth/demo-status"),
  demoLogin: () => apiRequest<AuthUserResponse>("/api/v1/auth/demo-login", { method: "POST" }),
  logout: async () => {
    try {
      await apiRequest<void>("/api/v1/auth/logout", { method: "POST" });
    } finally {
      clearMemoryCsrfToken();
    }
  },
  forgotPassword: (email: string) =>
    apiRequest<AcceptedResponse>("/api/v1/auth/forgot-password", {
      method: "POST",
      body: { email },
    }),
  resetPassword: (payload: ResetPasswordRequest) =>
    apiRequest<void>("/api/v1/auth/reset-password", { method: "POST", body: payload }),
  listSessions: () => apiRequest<SessionListResponse>("/api/v1/auth/sessions"),
  revokeSession: (sessionId: string) =>
    apiRequest<void>(`/api/v1/auth/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" }),
  deleteAccount: (password: string) =>
    apiRequest<AcceptedResponse>("/api/v1/auth/me", {
      method: "DELETE",
      body: { password },
    }),

  // Profile, topics, support
  getMyProfile: () => apiRequest<ProfileResponse>("/api/v1/profiles/me"),
  updateMyProfile: (payload: UpdateProfileRequest) =>
    apiRequest<ProfileResponse>("/api/v1/profiles/me", { method: "PATCH", body: payload }),
  listTopics: () => apiRequest<TopicListResponse>("/api/v1/topics"),
  getSupportResources: () => apiRequest<SupportResourcesResponse>("/api/v1/support-resources"),

  // Posts
  createPost: (payload: CreatePostRequest, idempotencyKey: string) =>
    apiRequest<PostOwnerResponse>("/api/v1/posts", {
      method: "POST",
      body: payload,
      idempotencyKey,
    }),
  listMyPosts: (params?: { status?: PostStatus | ""; cursor?: string | null; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.cursor) qs.set("cursor", params.cursor);
    if (params?.limit) qs.set("limit", String(params.limit));
    const q = qs.toString();
    return apiRequest<PostMineListResponse>(`/api/v1/posts/mine${q ? `?${q}` : ""}`);
  },
  getPost: (postId: string) =>
    apiRequest<PostDetail>(`/api/v1/posts/${encodeURIComponent(postId)}`),
  deletePost: (postId: string) =>
    apiRequest<void>(`/api/v1/posts/${encodeURIComponent(postId)}`, { method: "DELETE" }),
  blockPostAuthor: (postId: string) =>
    apiRequest<void>(`/api/v1/posts/${encodeURIComponent(postId)}/block-author`, {
      method: "POST",
    }),

  // Parallel stories, resonance moods, feedback
  getSimilarPosts: (postId: string) =>
    apiRequest<SimilarStoriesResponse>(`/api/v1/posts/${encodeURIComponent(postId)}/similar`),
  addResonance: (postId: string, fromPostId?: string | null, kind: ResonanceKind = "me_too") =>
    apiRequest<ResonanceCreatedResponse>(`/api/v1/posts/${encodeURIComponent(postId)}/resonance`, {
      method: "POST",
      body: {
        ...(fromPostId ? { from_post_id: fromPostId } : {}),
        kind,
      },
    }),
  removeResonance: (postId: string) =>
    apiRequest<void>(`/api/v1/posts/${encodeURIComponent(postId)}/resonance`, {
      method: "DELETE",
    }),
  sendImpressionFeedback: (impressionId: string, value: ImpressionFeedbackValue) =>
    apiRequest<void>(`/api/v1/impressions/${encodeURIComponent(impressionId)}/feedback`, {
      method: "POST",
      body: { value },
    }),

  // Threads & delayed letters
  createThread: (postId: string, content: string, idempotencyKey: string) =>
    apiRequest<ThreadCreatedResponse>(`/api/v1/posts/${encodeURIComponent(postId)}/threads`, {
      method: "POST",
      body: { content },
      idempotencyKey,
    }),
  listThreads: (params?: { status?: ThreadStatus | ""; cursor?: string | null; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.status) qs.set("status", params.status);
    if (params?.cursor) qs.set("cursor", params.cursor);
    if (params?.limit) qs.set("limit", String(params.limit));
    const q = qs.toString();
    return apiRequest<ThreadListResponse>(`/api/v1/threads${q ? `?${q}` : ""}`);
  },
  getThread: (threadId: string) =>
    apiRequest<ThreadDetailResponse>(`/api/v1/threads/${encodeURIComponent(threadId)}`),
  acceptThread: (threadId: string) =>
    apiRequest<ThreadStatusResponse>(`/api/v1/threads/${encodeURIComponent(threadId)}/accept`, {
      method: "POST",
    }),
  declineThread: (threadId: string) =>
    apiRequest<ThreadStatusResponse>(`/api/v1/threads/${encodeURIComponent(threadId)}/decline`, {
      method: "POST",
    }),
  sendMessage: (threadId: string, content: string, idempotencyKey: string) =>
    apiRequest<LetterMessageCreatedResponse>(
      `/api/v1/threads/${encodeURIComponent(threadId)}/messages`,
      {
        method: "POST",
        body: { content },
        idempotencyKey,
      }
    ),
  markMessageRead: (threadId: string, messageId: string) =>
    apiRequest<void>(
      `/api/v1/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/read`,
      { method: "POST" }
    ),
  closeThread: (threadId: string) =>
    apiRequest<ThreadStatusResponse>(`/api/v1/threads/${encodeURIComponent(threadId)}/close`, {
      method: "POST",
    }),
  extendThread: (threadId: string) =>
    apiRequest<ThreadExtendResponse>(`/api/v1/threads/${encodeURIComponent(threadId)}/extend`, {
      method: "POST",
    }),
  blockThread: (threadId: string) =>
    apiRequest<ThreadStatusResponse>(`/api/v1/threads/${encodeURIComponent(threadId)}/block`, {
      method: "POST",
    }),

  // Rituals: Nightly Prompt, Daily Bottle, Time Capsules
  getTonightPrompt: () => apiRequest<NightlyPromptResponse>("/api/v1/prompts/tonight"),
  getTodayBottle: () => apiRequest<DailyBottleResponse>("/api/v1/bottles/today"),
  pickDailyBottle: (topicId?: number | null) =>
    apiRequest<DailyBottleResponse>("/api/v1/bottles/pick", {
      method: "POST",
      body: topicId ? { topic_id: topicId } : {},
    }),
  createTimeCapsule: (payload: CreateTimeCapsuleRequest, idempotencyKey: string) =>
    apiRequest<TimeCapsuleSummary>("/api/v1/capsules", {
      method: "POST",
      body: payload,
      idempotencyKey,
    }),
  listTimeCapsules: () => apiRequest<TimeCapsuleListResponse>("/api/v1/capsules"),
  getTimeCapsule: (capsuleId: string) =>
    apiRequest<TimeCapsuleDetailResponse>(`/api/v1/capsules/${encodeURIComponent(capsuleId)}`),
  deleteTimeCapsule: (capsuleId: string) =>
    apiRequest<void>(`/api/v1/capsules/${encodeURIComponent(capsuleId)}`, { method: "DELETE" }),

  // Flagship 006: Night Gate, Lit Windows, Warm Glow, Night Ticket
  getNightStatus: () => apiRequest<NightStatusResponse>("/api/v1/night/status"),
  checkinNightMood: (mood: NightMood) =>
    apiRequest<NightStatusResponse>("/api/v1/night/checkin", { method: "POST", body: { mood } }),
  sendNightGlow: () => apiRequest<NightGlowResponse>("/api/v1/night/glow", { method: "POST" }),
  getNightTicket: () => apiRequest<NightTicketResponse>("/api/v1/night/ticket"),

  // Flagship 006: Unsent Letters Exchange ("Bưu Điện Thư Thất Lạc")
  getTodayUnsent: () => apiRequest<UnsentTodayResponse>("/api/v1/unsent/today"),
  pickUnsentLetter: (recipientTag?: UnsentRecipientTag | null) =>
    apiRequest<PickUnsentResponse>("/api/v1/unsent/pick", {
      method: "POST",
      body: recipientTag ? { recipient_tag: recipientTag } : {},
    }),

  // Flagship 006: 3 Blind Doors ("3 Cánh Cửa Trong Bóng Tối")
  listDoors: () => apiRequest<DoorListResponse>("/api/v1/doors"),
  enterDoors: (moodTag: NightMood, round1Answer: string) =>
    apiRequest<EnterDoorResponse>("/api/v1/doors/enter", {
      method: "POST",
      body: { mood_tag: moodTag, round_1_answer: round1Answer },
    }),
  getDoorSession: (sessionId: string) =>
    apiRequest<DoorSessionDetailResponse>(`/api/v1/doors/${encodeURIComponent(sessionId)}`),
  submitDoorAnswer: (sessionId: string, roundNo: 2 | 3, content: string) =>
    apiRequest<SubmitDoorAnswerResponse>(`/api/v1/doors/${encodeURIComponent(sessionId)}/answers`, {
      method: "POST",
      body: { round_no: roundNo, content },
    }),
  continueDoorToLetters: (sessionId: string) =>
    apiRequest<ContinueDoorResponse>(`/api/v1/doors/${encodeURIComponent(sessionId)}/continue`, {
      method: "POST",
    }),
  closeDoorSession: (sessionId: string) =>
    apiRequest<void>(`/api/v1/doors/${encodeURIComponent(sessionId)}/close`, { method: "POST" }),
  blockDoorPartner: (sessionId: string) =>
    apiRequest<void>(`/api/v1/doors/${encodeURIComponent(sessionId)}/block`, { method: "POST" }),
  reportDoorPartner: (sessionId: string, payload: ReportDoorRequest) =>
    apiRequest<ReportCreatedResponse>(`/api/v1/doors/${encodeURIComponent(sessionId)}/report`, {
      method: "POST",
      body: payload,
    }),

  // Reports
  createReport: (payload: {
    target_type: ReportTargetType;
    target_id: string;
    reason: ReportReason;
    detail?: string | null;
  }) =>
    apiRequest<ReportCreatedResponse>("/api/v1/reports", {
      method: "POST",
      body: {
        target_type: payload.target_type,
        target_id: payload.target_id,
        reason: payload.reason,
        detail: payload.detail?.trim() ? payload.detail.trim() : null,
      },
    }),
};

