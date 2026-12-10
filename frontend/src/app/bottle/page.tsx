"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  api,
  ApiError,
  type DailyBottleResponse,
  type PostPublicResponse,
  type ResonanceKind,
  type TopicItem,
  type UnsentRecipientTag,
  type UnsentTodayResponse,
} from "@/lib/api";
import { useAuth } from "@/lib/context";
import {
  displayAuthorName,
  formatLocalDateTime,
  POST_TYPE_LABELS,
  RESONANCE_MOODS,
  UNSENT_RECIPIENT_OPTIONS,
} from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { ReportModal } from "@/components/ReportModal";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

type SeaTab = "unsent" | "bottle";

function PublicStoryCard({
  post,
  isUnsent,
  onReport,
}: {
  post: PostPublicResponse;
  isUnsent?: boolean;
  onReport: (postId: string) => void;
}) {
  const [myMood, setMyMood] = useState<ResonanceKind | null>(
    post.my_resonance_kind ?? (post.resonated_by_me ? "me_too" : null)
  );
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<ApiError | null>(null);

  const handleMood = async (kind: ResonanceKind) => {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      if (myMood === kind) {
        await api.removeResonance(post.id);
        setMyMood(null);
      } else {
        if (myMood !== null) {
          await api.removeResonance(post.id);
        }
        await api.addResonance(post.id, null, kind);
        setMyMood(kind);
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <article className="space-y-4">
      <div className="ah-card space-y-5 p-6 sm:p-7">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-subtle)] pb-4 text-xs text-[var(--text-muted)]">
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            {post.unsent_recipient_label && (
              <span className="rounded-full bg-[var(--accent-amber)]/16 px-2.5 py-0.5 font-medium text-[var(--accent-amber)]">
                ✦ {post.unsent_recipient_label}
              </span>
            )}
            <span className="font-medium text-[var(--text-secondary)]">
              {displayAuthorName(post.author)}
            </span>
            <span aria-hidden="true">•</span>
            <span>{POST_TYPE_LABELS[post.type] || post.type}</span>
            {post.topic && (
              <>
                <span aria-hidden="true">•</span>
                <span>{post.topic.name}</span>
              </>
            )}
            <span aria-hidden="true">•</span>
            <span>{formatLocalDateTime(post.published_at)}</span>
          </div>

          <button
            type="button"
            onClick={() => onReport(post.id)}
            className="ah-btn-ghost !min-h-7 !px-2.5 !text-xs"
          >
            Báo cáo
          </button>
        </header>

        {post.prompt_question && (
          <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-4 py-2.5 text-xs italic text-[var(--accent-amber)]">
            ✦ Câu hỏi đêm: “{post.prompt_question}”
          </p>
        )}

        <div className="ah-reading-prose">{post.content}</div>

        <ErrorNotice error={err} />

        <div className="space-y-3.5 border-t border-[var(--border-subtle)] pt-4">
          <div className="flex flex-wrap items-center gap-2">
            {RESONANCE_MOODS.map((m) => {
              const active = myMood === m.kind;
              return (
                <button
                  key={m.kind}
                  type="button"
                  disabled={busy}
                  aria-pressed={active}
                  onClick={() => void handleMood(m.kind)}
                  className={active ? "ah-btn-primary !min-h-9 !px-3.5 !text-xs" : "ah-btn-secondary !min-h-9 !px-3.5 !text-xs"}
                >
                  <span aria-hidden="true">{m.symbol}</span>
                  <span>{m.label}</span>
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <Link href={`/posts/${post.id}/reply`} className="ah-btn-secondary">
              {isUnsent
                ? "Viết lời hồi âm thay người không thể gửi"
                : "Viết thư hồi đáp cho tác giả"}
            </Link>
            <Link href={`/posts/${post.id}`} className="text-xs text-[var(--text-muted)] hover:text-[var(--text-primary)]">
              Mở trang đọc riêng →
            </Link>
          </div>
        </div>
      </div>
    </article>
  );
}

export default function NightSeaPage() {
  const router = useRouter();
  const { markRestricted } = useAuth();

  const [tab, setTab] = useState<SeaTab>("unsent");
  const [bottle, setBottle] = useState<DailyBottleResponse | null>(null);
  const [unsentToday, setUnsentToday] = useState<UnsentTodayResponse | null>(null);
  const [topics, setTopics] = useState<TopicItem[]>([]);

  const [topicId, setTopicId] = useState<number | null>(null);
  const [recipientTag, setRecipientTag] = useState<UnsentRecipientTag | "">("");

  const [loading, setLoading] = useState(true);
  const [pickingBottle, setPickingBottle] = useState(false);
  const [pickingUnsent, setPickingUnsent] = useState(false);
  const [emptyNotice, setEmptyNotice] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [reportPostId, setReportPostId] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [todayBottle, todayUnsent, topicsRes] = await Promise.all([
        api.getTodayBottle(),
        api.getTodayUnsent(),
        api.listTopics(),
      ]);
      setBottle(todayBottle);
      setUnsentToday(todayUnsent);
      setTopics(topicsRes.items);
    } catch (err) {
      if (err instanceof ApiError && err.code === "ACCOUNT_RESTRICTED") {
        markRestricted();
        return;
      }
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setLoading(false);
    }
  }, [markRestricted]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handlePickUnsent = async () => {
    setPickingUnsent(true);
    setEmptyNotice(null);
    setError(null);
    try {
      const res = await api.pickUnsentLetter(recipientTag || null);
      if (res.status === "picked" && res.post) {
        setUnsentToday((prev) =>
          prev
            ? {
                ...prev,
                picked_today_count: prev.picked_today_count + 1,
                remaining_today: res.remaining_today,
                items: [res.post!, ...(prev.items ?? [])],
              }
            : prev
        );
      } else if (res.status === "limit_reached") {
        setEmptyNotice("Đêm nay bạn đã nhận đủ 3 lá thư thất lạc rồi — hẹn bạn đêm mai ghé nghe tiếp nhé.");
      } else {
        setEmptyNotice(
          "Hiện chưa có lá thư thất lạc mới nào khớp với nhãn này. Bạn có thể chọn «Tất cả nhãn» hoặc tự thả lá thư đầu tiên tại trang Viết."
        );
      }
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
      setPickingUnsent(false);
    }
  };

  const handlePickBottle = async () => {
    setPickingBottle(true);
    setEmptyNotice(null);
    setError(null);
    try {
      const res = await api.pickDailyBottle(topicId);
      setBottle(res);
      if (!res.post) {
        setEmptyNotice(
          "Hiện chưa có câu chuyện mới nào chưa đọc khớp với chủ đề này. Bạn có thể thử chọn «Ngẫu nhiên mọi chủ đề»."
        );
      }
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
      setPickingBottle(false);
    }
  };

  return (
    <AppShell requireVerified>
      <section className="space-y-6">
        <header className="space-y-1.5">
          <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Biển Đêm</h1>
          <p className="text-sm text-[var(--text-secondary)]">
            Lắng nghe hộ một lá thư thất lạc chưa từng gửi ngoài đời, hoặc vớt một chai thư ngẫu nhiên trôi trong đêm.
          </p>
        </header>

        {/* Clean 2-tab switcher */}
        <div className="grid grid-cols-2 gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-1.5">
          <button
            type="button"
            aria-pressed={tab === "unsent"}
            onClick={() => {
              setTab("unsent");
              setEmptyNotice(null);
            }}
            className={`min-h-11 rounded-xl px-3 text-xs font-medium transition-colors sm:text-sm ${
              tab === "unsent"
                ? "bg-[var(--bg-elevated)] text-[var(--accent-amber)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            ✦ Thư thất lạc ({unsentToday?.remaining_today ?? 0}/{unsentToday?.limit_per_night ?? 3} lượt)
          </button>
          <button
            type="button"
            aria-pressed={tab === "bottle"}
            onClick={() => {
              setTab("bottle");
              setEmptyNotice(null);
            }}
            className={`min-h-11 rounded-xl px-3 text-xs font-medium transition-colors sm:text-sm ${
              tab === "bottle"
                ? "bg-[var(--bg-elevated)] text-[var(--accent-amber)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            Chai thư mỗi ngày
          </button>
        </div>

        <ErrorNotice error={error} />

        {loading ? (
          <LoadingView label="Đang nhìn ra mặt nước đêm..." />
        ) : tab === "unsent" ? (
          <div className="space-y-6">
            <div className="ah-card space-y-5 p-6 sm:p-7">
              <div className="space-y-1.5">
                <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                  Bưu Điện Thư Thất Lạc
                </p>
                <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                  Mỗi đêm bạn có thể nhận đọc hộ tối đa{" "}
                  <strong className="text-[var(--text-primary)]">{unsentToday?.limit_per_night ?? 3}</strong> lá thư
                  không bao giờ gửi được ngoài đời thật — và gửi lại một lời hồi âm ấm áp nếu thấy đồng cảm.
                </p>
              </div>

              <div className="flex flex-wrap items-end gap-3">
                <div className="min-w-[220px] flex-1 space-y-1.5">
                  <label htmlFor="unsent-tag-filter" className="block text-xs text-[var(--text-muted)]">
                    Lọc theo người nhận tượng trưng
                  </label>
                  <select
                    id="unsent-tag-filter"
                    value={recipientTag}
                    onChange={(e) => setRecipientTag(e.target.value as UnsentRecipientTag | "")}
                    className="ah-input !min-h-10 !text-sm"
                  >
                    <option value="">Tất cả nhãn thư thất lạc</option>
                    {UNSENT_RECIPIENT_OPTIONS.map((o) => (
                      <option key={o.key} value={o.key}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="button"
                  disabled={pickingUnsent || (unsentToday?.remaining_today ?? 0) <= 0}
                  onClick={() => void handlePickUnsent()}
                  className="ah-btn-primary"
                >
                  {pickingUnsent
                    ? "Đang tìm thư thất lạc..."
                    : (unsentToday?.remaining_today ?? 0) <= 0
                    ? "Đã nhận đủ lượt đêm nay"
                    : "Nhận đọc hộ 1 lá thư thất lạc"}
                </button>
              </div>

              {emptyNotice && (
                <p role="status" className="rounded-xl bg-[var(--bg-elevated)] px-4 py-3 text-xs text-[var(--text-secondary)]">
                  {emptyNotice}
                </p>
              )}

              <div className="border-t border-[var(--border-subtle)] pt-3 text-xs text-[var(--text-muted)]">
                Bạn cũng có một lá thư không dám gửi ngoài đời?{" "}
                <Link href="/write?mode=unsent" className="text-[var(--accent-amber)] underline">
                  Viết &amp; thả vào Bưu Điện Thư Thất Lạc →
                </Link>
              </div>
            </div>

            {unsentToday && (unsentToday.items ?? []).length > 0 && (
              <div className="space-y-5">
                <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                  Những lá thư thất lạc bạn đang cầm trên tay đêm nay
                </h2>
                {(unsentToday.items ?? []).map((p) => (
                  <PublicStoryCard
                    key={p.id}
                    post={p}
                    isUnsent
                    onReport={(pid) => setReportPostId(pid)}
                  />
                ))}
              </div>
            )}
          </div>
        ) : bottle?.post ? (
          <PublicStoryCard post={bottle.post} onReport={(pid) => setReportPostId(pid)} />
        ) : (
          <div className="ah-card space-y-6 p-7 text-center sm:p-9">
            <div className="mx-auto max-w-md space-y-2.5">
              <p className="font-editorial text-xl text-[var(--text-primary)]">
                Có một chai thư đang trôi khẽ trong đêm.
              </p>
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                Mỗi đêm bạn có thể vớt đúng một câu chuyện ngẫu nhiên chưa từng đọc — ngay cả khi tối nay bạn chưa muốn
                viết.
              </p>
            </div>

            <div className="mx-auto max-w-xs space-y-1.5 text-left">
              <label htmlFor="bottle-topic" className="block text-xs text-[var(--text-muted)]">
                Chọn chủ đề muốn lắng nghe (hoặc để ngẫu nhiên)
              </label>
              <select
                id="bottle-topic"
                value={topicId ?? ""}
                onChange={(e) => setTopicId(e.target.value ? Number(e.target.value) : null)}
                className="ah-input !min-h-10 !text-sm"
              >
                <option value="">Ngẫu nhiên mọi chủ đề</option>
                {topics.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </select>
            </div>

            {emptyNotice && (
              <p role="status" className="mx-auto max-w-md rounded-xl bg-[var(--bg-elevated)] px-4 py-3 text-xs text-[var(--text-secondary)]">
                {emptyNotice}
              </p>
            )}

            <div>
              <button
                type="button"
                disabled={pickingBottle}
                onClick={() => void handlePickBottle()}
                className="ah-btn-primary"
              >
                {pickingBottle ? "Đang vớt chai thư..." : "Vớt 1 chai thư đêm nay"}
              </button>
            </div>
          </div>
        )}

        {reportPostId && (
          <ReportModal
            open={true}
            targetType="post"
            targetId={reportPostId}
            onClose={() => setReportPostId(null)}
          />
        )}
      </section>
    </AppShell>
  );
}
