"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  api,
  ApiError,
  type NightlyPromptResponse,
  type PostOwnerResponse,
  type TimeCapsuleSummary,
  type TopicItem,
  type UnsentRecipientTag,
} from "@/lib/api";
import { useAuth } from "@/lib/context";
import { formatLocalDate, UNSENT_RECIPIENT_OPTIONS } from "@/lib/copy";
import { useIdempotencyKey } from "@/lib/hooks";
import { AppShell } from "@/components/AppShell";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice } from "@/components/SystemStates";

const MAX_POST_CHARS = 10_000;
type WriteMode = "story" | "unsent" | "letter" | "capsule";

const WRITE_MODES: ReadonlyArray<{ key: WriteMode; label: string }> = [
  { key: "story", label: "Câu chuyện" },
  { key: "unsent", label: "Thư thất lạc" },
  { key: "letter", label: "Lá thư tự do" },
  { key: "capsule", label: "Gửi mình tương lai" },
];

export default function WritePage() {
  const router = useRouter();
  const { markRestricted } = useAuth();

  // Strictly in-memory state — NEVER persisted to localStorage, IndexedDB, or URL.
  const [writeMode, setWriteMode] = useState<WriteMode>("story");
  const [content, setContent] = useState("");
  const [isAnonymous, setIsAnonymous] = useState(true);
  const [topicId, setTopicId] = useState<number | null>(null);
  const [topics, setTopics] = useState<TopicItem[]>([]);

  // Unsent Letter options ("Bưu Điện Thư Thất Lạc")
  const [unsentTag, setUnsentTag] = useState<UnsentRecipientTag>("ex_lover");
  const [allowProxyReply, setAllowProxyReply] = useState(true);

  // Nightly Prompt
  const [nightlyPrompt, setNightlyPrompt] = useState<NightlyPromptResponse | null>(null);
  const [usePrompt, setUsePrompt] = useState(false);

  // Time Capsule options
  const [capsuleTitle, setCapsuleTitle] = useState("");
  const [capsuleDays, setCapsuleDays] = useState<7 | 30 | 90>(7);
  const [createdCapsule, setCreatedCapsule] = useState<TimeCapsuleSummary | null>(null);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiError | string | null>(null);
  const [received, setReceived] = useState<PostOwnerResponse | null>(null);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const m = new URLSearchParams(window.location.search).get("mode");
      if (m === "unsent" || m === "story" || m === "letter" || m === "capsule") {
        setWriteMode(m);
      }
    }
  }, []);

  const activePromptKey = writeMode !== "capsule" && usePrompt ? nightlyPrompt?.prompt_key ?? "" : "";
  const activeUnsentKey = writeMode === "unsent" ? `${unsentTag}|${allowProxyReply}` : "";
  const signature = `${writeMode}|${isAnonymous}|${topicId ?? ""}|${activePromptKey}|${activeUnsentKey}|${capsuleDays}|${capsuleTitle}|${content}`;
  const { key: idempotencyKey, rotate: rotateIdempotencyKey } = useIdempotencyKey(signature);

  useEffect(() => {
    let cancelled = false;
    Promise.allSettled([api.listTopics(), api.getTonightPrompt()]).then(([topicsRes, promptRes]) => {
      if (cancelled) return;
      if (topicsRes.status === "fulfilled") setTopics(topicsRes.value.items);
      if (promptRes.status === "fulfilled") setNightlyPrompt(promptRes.value);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleTogglePrompt = () => {
    setUsePrompt((prev) => {
      const next = !prev;
      if (next && topicId === null && nightlyPrompt?.suggested_topic_id) {
        setTopicId(nightlyPrompt.suggested_topic_id);
      }
      return next;
    });
  };

  const selectedUnsentMeta =
    UNSENT_RECIPIENT_OPTIONS.find((o) => o.key === unsentTag) ?? UNSENT_RECIPIENT_OPTIONS[0];

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = content.trim();
    if (!trimmed) {
      setError("Hãy viết vài dòng trước khi gửi nhé.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      if (writeMode === "capsule") {
        const cap = await api.createTimeCapsule(
          {
            title: capsuleTitle.trim() ? capsuleTitle.trim() : null,
            content: trimmed,
            delay_days: capsuleDays,
          },
          idempotencyKey
        );
        setContent("");
        setCapsuleTitle("");
        setCreatedCapsule(cap);
        rotateIdempotencyKey();
        return;
      }

      const created = await api.createPost(
        {
          type: writeMode === "story" ? "story" : "letter",
          content: trimmed,
          topic_id: topicId,
          is_anonymous: isAnonymous,
          prompt_key: usePrompt && nightlyPrompt ? nightlyPrompt.prompt_key : null,
          unsent_recipient: writeMode === "unsent" ? unsentTag : null,
          allow_proxy_reply: writeMode === "unsent" ? allowProxyReply : false,
        },
        idempotencyKey
      );
      setContent("");
      setReceived(created);
      rotateIdempotencyKey();
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "EMAIL_NOT_VERIFIED") {
          router.replace("/verify-pending");
          return;
        }
        if (err.code === "ACCOUNT_RESTRICTED") {
          markRestricted();
          return;
        }
        setError(err);
      } else {
        setError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AppShell requireVerified>
      {createdCapsule ? (
        <section className="ah-card space-y-5 p-6 sm:p-8">
          <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
            Thư gửi tương lai đã niêm phong
          </p>
          <h1 className="font-editorial text-2xl font-normal leading-snug">
            Lá thư của bạn đã được cất kỹ cho {createdCapsule.delay_days} ngày tới.
          </h1>
          <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
            Chỉ một mình bạn có thể mở lá thư này vào ngày{" "}
            <strong className="text-[var(--text-primary)]">
              {formatLocalDate(createdCapsule.deliver_at)}
            </strong>
            . Trước ngày đó, nội dung sẽ được giữ kín để bạn có thể gặp lại cảm xúc hôm nay một cách trọn vẹn.
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Link href="/capsules" className="ah-btn-primary">
              Xem hộp thư tương lai
            </Link>
            <button
              type="button"
              onClick={() => {
                setCreatedCapsule(null);
                setError(null);
              }}
              className="ah-btn-secondary"
            >
              Viết tiếp bài khác
            </button>
          </div>
        </section>
      ) : received ? (
        <section className="space-y-6">
          <div className="ah-card space-y-5 p-6 sm:p-8">
            <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
              {received.unsent_recipient_label
                ? `Thư thất lạc · ${received.unsent_recipient_label}`
                : "Đã nhận"}
            </p>

            {received.status === "crisis" ? (
              <>
                <h1 className="font-editorial text-2xl font-normal leading-snug">
                  Cảm ơn bạn đã tin tưởng viết ra điều này.
                </h1>
                <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                  Bài viết này hiện được giữ riêng và chưa hiển thị với ai khác. Nếu lúc này mọi thứ đang trở nên quá sức,
                  mong bạn hãy tìm đến một người đáng tin cậy hoặc dịch vụ hỗ trợ gần bạn.
                </p>
              </>
            ) : received.status === "published" ? (
              <>
                <h1 className="font-editorial text-2xl font-normal leading-snug">
                  {received.unsent_recipient_label
                    ? "Lá thư thất lạc của bạn đã được hạ cánh tại Bưu Điện Đêm."
                    : "Cảm ơn bạn đã viết. Bài của bạn đã được đăng."}
                </h1>
                <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                  {received.allow_proxy_reply
                    ? "Một người lạ tử tế tại Biển Đêm có thể nhận đọc hộ lá thư này và gửi lại lời hồi âm dịu dàng cho bạn."
                    : "Bạn có thể đọc những câu chuyện song song gần với điều bạn vừa chia sẻ."}
                </p>
              </>
            ) : (
              <>
                <h1 className="font-editorial text-2xl font-normal leading-snug">
                  Cảm ơn bạn đã viết.
                </h1>
                <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                  Bài của bạn đang được xem xét và sẽ xuất hiện khi được duyệt. Trong lúc chờ đợi, bạn có thể bước vào{" "}
                  <Link href="/doors" className="text-[var(--accent-amber)] underline">
                    3 Cánh Cửa
                  </Link>{" "}
                  hoặc ghé{" "}
                  <Link href="/bottle" className="text-[var(--accent-amber)] underline">
                    Biển Đêm
                  </Link>{" "}
                  để lắng nghe một người lạ khác.
                </p>
              </>
            )}

            {received.queued_for_night && (
              <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 px-4 py-3 text-xs text-[var(--text-secondary)]">
                ✦ Bưu Điện Đêm đang nghỉ ngày (khóa mềm) — bài của bạn đã được đặt sẵn vào ca đêm và sẽ đón nhiều bạn
                đồng hành hơn khi đèn bật lúc 22:00.
              </p>
            )}

            {(received.status === "crisis" || received.support) && (
              <SupportBox payload={received.support} variant="prominent" />
            )}

            <div className="flex flex-wrap items-center gap-3 pt-2">
              {received.status === "published" && (
                <Link href={`/posts/${received.id}/similar`} className="ah-btn-primary">
                  Xem truyện song song
                </Link>
              )}
              <Link href={`/posts/${received.id}`} className="ah-btn-secondary">
                Xem bài vừa viết
              </Link>
              <Link href="/doors" className="ah-btn-ghost">
                Mở 3 Cánh Cửa
              </Link>
              <button
                type="button"
                onClick={() => {
                  setReceived(null);
                  setError(null);
                }}
                className="ah-btn-ghost"
              >
                Viết bài khác
              </button>
            </div>
          </div>
        </section>
      ) : (
        <section className="space-y-6">
          <header className="flex flex-wrap items-end justify-between gap-3">
            <div className="space-y-1.5">
              <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Viết cho đêm nay</h1>
              <p className="text-sm text-[var(--text-secondary)]">
                Viết chậm rãi theo nhịp của bạn. Nội dung chưa gửi sẽ không được lưu vào trình duyệt.
              </p>
            </div>
            <Link href="/doors" className="ah-btn-ghost !text-xs">
              Muốn trò chuyện ngay? Mở 3 Cánh Cửa →
            </Link>
          </header>

          {/* Câu hỏi đêm nay (Nightly Prompt) */}
          {nightlyPrompt && writeMode !== "capsule" && writeMode !== "unsent" && (
            <div
              className={`rounded-2xl border p-5 transition-colors ${
                usePrompt
                  ? "border-[var(--accent-amber)]/60 bg-[var(--accent-amber)]/10"
                  : "border-[var(--border-subtle)] bg-[var(--bg-surface)]"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                  ✦ Câu hỏi đêm nay
                </span>
                <button
                  type="button"
                  aria-pressed={usePrompt}
                  onClick={handleTogglePrompt}
                  className={
                    usePrompt
                      ? "ah-btn-primary !min-h-8 !px-3.5 !py-1 !text-xs"
                      : "ah-btn-secondary !min-h-8 !px-3.5 !py-1 !text-xs"
                  }
                >
                  {usePrompt ? "✓ Đang viết theo câu hỏi này" : "Viết theo gợi ý này"}
                </button>
              </div>
              <p className="font-editorial mt-2.5 text-lg leading-snug text-[var(--text-primary)]">
                “{nightlyPrompt.question}”
              </p>
              <p className="mt-1.5 text-xs text-[var(--text-secondary)]">{nightlyPrompt.hint}</p>
            </div>
          )}

          <SupportBox variant="compact" />

          <form onSubmit={handleSubmit} className="ah-card space-y-6 p-5 sm:p-7">
            <fieldset className="space-y-2">
              <legend className="text-xs uppercase tracking-[0.14em] text-[var(--text-muted)]">
                Chọn hình thức
              </legend>
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                {WRITE_MODES.map((m) => {
                  const active = writeMode === m.key;
                  return (
                    <button
                      key={m.key}
                      type="button"
                      onClick={() => setWriteMode(m.key)}
                      aria-pressed={active}
                      className={`min-h-11 rounded-xl border px-3 py-2 text-xs font-medium transition-colors sm:text-sm ${
                        active
                          ? "border-[var(--accent-amber)] bg-[var(--accent-amber)]/14 text-[var(--accent-amber)]"
                          : "border-[var(--border-subtle)] bg-[var(--bg-elevated)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {m.label}
                    </button>
                  );
                })}
              </div>
            </fieldset>

            {/* Unsent Letter recipient selector */}
            {writeMode === "unsent" && (
              <div className="space-y-4 rounded-2xl border border-[var(--accent-amber)]/35 bg-[var(--bg-elevated)]/60 p-4 sm:p-5">
                <div className="space-y-1">
                  <p className="text-xs uppercase tracking-[0.14em] text-[var(--accent-amber)]">
                    ✦ Bưu Điện Thư Thất Lạc
                  </p>
                  <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                    Viết lá thư bạn không bao giờ dám (hoặc không còn cơ hội) gửi ngoài đời thật.
                  </p>
                </div>

                <div className="flex flex-wrap gap-2">
                  {UNSENT_RECIPIENT_OPTIONS.map((opt) => {
                    const active = unsentTag === opt.key;
                    return (
                      <button
                        key={opt.key}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setUnsentTag(opt.key)}
                        className={
                          active
                            ? "ah-btn-primary !min-h-9 !px-3.5 !text-xs"
                            : "ah-btn-secondary !min-h-9 !px-3.5 !text-xs"
                        }
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>

                <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3.5">
                  <input
                    type="checkbox"
                    checked={allowProxyReply}
                    onChange={(e) => setAllowProxyReply(e.target.checked)}
                    className="mt-0.5 h-4 w-4 accent-[var(--accent-amber)]"
                  />
                  <span className="space-y-0.5 text-xs leading-relaxed">
                    <strong className="block font-medium text-[var(--text-primary)]">
                      Cho phép một người lạ lắng nghe &amp; hồi âm hộ lá thư này
                    </strong>
                    <span className="block text-[var(--text-muted)]">
                      Người lạ tại Biển Đêm có thể nhận đọc lá thư thất lạc này và gửi lại một lời hồi âm ấm áp thay
                      cho người bạn không thể gửi.
                    </span>
                  </span>
                </label>
              </div>
            )}

            {writeMode === "capsule" && (
              <div className="grid gap-4 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label htmlFor="capsule-title" className="block text-xs text-[var(--text-secondary)]">
                    Tiêu đề nhỏ (không bắt buộc)
                  </label>
                  <input
                    id="capsule-title"
                    type="text"
                    maxLength={120}
                    value={capsuleTitle}
                    onChange={(e) => setCapsuleTitle(e.target.value)}
                    placeholder="Ví dụ: Gửi mình của tháng sau..."
                    className="ah-input !min-h-10 !text-sm"
                  />
                </div>
                <div className="space-y-1.5">
                  <span className="block text-xs text-[var(--text-secondary)]">Ngày mở niêm phong</span>
                  <div className="grid grid-cols-3 gap-2">
                    {([7, 30, 90] as const).map((d) => (
                      <button
                        key={d}
                        type="button"
                        aria-pressed={capsuleDays === d}
                        onClick={() => setCapsuleDays(d)}
                        className={`min-h-10 rounded-xl border text-xs font-medium ${
                          capsuleDays === d
                            ? "border-[var(--accent-amber)] bg-[var(--accent-amber)]/16 text-[var(--accent-amber)]"
                            : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)]"
                        }`}
                      >
                        Sau {d} ngày
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}

            <div className="space-y-2">
              <label htmlFor="write-content" className="sr-only">
                Nội dung bài viết
              </label>
              <textarea
                id="write-content"
                rows={11}
                maxLength={MAX_POST_CHARS}
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder={
                  writeMode === "capsule"
                    ? `Viết một lá thư chỉ riêng bạn sẽ đọc lại sau ${capsuleDays} ngày nữa...`
                    : writeMode === "unsent"
                    ? selectedUnsentMeta.placeholder
                    : usePrompt && nightlyPrompt
                    ? nightlyPrompt.question
                    : writeMode === "story"
                    ? "Hôm nay có điều gì khiến bạn còn thức..."
                    : "Gửi một người mà bạn chưa từng gửi lá thư này..."
                }
                className="ah-input font-editorial min-h-[260px] resize-y !p-4 !text-[1.06rem] !leading-[1.85]"
              />
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                <span>
                  {writeMode === "capsule"
                    ? "Lá thư này chỉ dành riêng cho một mình bạn — không ai khác và không người duyệt nào đọc."
                    : "Xin đừng để lại số điện thoại, tên thật hay địa chỉ của mình hoặc của người khác."}
                </span>
                <span>
                  {content.length.toLocaleString("vi-VN")} / {MAX_POST_CHARS.toLocaleString("vi-VN")}
                </span>
              </div>
            </div>

            {writeMode !== "capsule" && (
              <div className="grid gap-4 border-t border-[var(--border-subtle)] pt-5 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label htmlFor="write-topic" className="block text-sm text-[var(--text-secondary)]">
                    Chủ đề (không bắt buộc)
                  </label>
                  <select
                    id="write-topic"
                    value={topicId ?? ""}
                    onChange={(e) => setTopicId(e.target.value ? Number(e.target.value) : null)}
                    className="ah-input"
                  >
                    <option value="">Không chọn chủ đề</option>
                    {topics.map((topic) => (
                      <option key={topic.id} value={topic.id}>
                        {topic.name}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/70 p-3.5">
                  <label className="flex cursor-pointer items-center justify-between gap-3">
                    <span className="text-sm font-medium text-[var(--text-primary)]">Đăng ẩn danh</span>
                    <input
                      type="checkbox"
                      checked={isAnonymous}
                      onChange={(e) => setIsAnonymous(e.target.checked)}
                      className="h-5 w-5 accent-[var(--accent-amber)]"
                    />
                  </label>
                  <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-muted)]">
                    {isAnonymous
                      ? "Đang bật: người khác thấy «Một người lạ»."
                      : "Đang tắt: người khác thấy tên gọi (nickname) của bạn."}
                  </p>
                </div>
              </div>
            )}

            <ErrorNotice error={error} context="post" />

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <span className="text-xs text-[var(--text-muted)]">
                {writeMode === "capsule" ? (
                  <Link href="/capsules" className="text-[var(--accent-amber)] hover:underline">
                    Xem các lá thư tương lai đã niêm phong →
                  </Link>
                ) : (
                  "Trong bản thử nghiệm kín, bài sẽ được xem xét trước khi hiển thị."
                )}
              </span>
              <button
                type="submit"
                disabled={submitting || !content.trim()}
                className="ah-btn-primary w-full sm:w-auto"
              >
                {submitting
                  ? "Đang lưu..."
                  : writeMode === "capsule"
                  ? `Niêm phong (${capsuleDays} ngày)`
                  : writeMode === "unsent"
                  ? "Thả vào Bưu Điện Thư Thất Lạc"
                  : "Gửi đi"}
              </button>
            </div>
          </form>
        </section>
      )}
    </AppShell>
  );
}
