"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, ApiError, type ThreadListItem } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { formatLocalDateTime, THREAD_KIND_LABELS, THREAD_STATUS_LABELS } from "@/lib/copy";
import { useVisibilityPolling } from "@/lib/hooks";
import { AppShell } from "@/components/AppShell";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

function ThreadRow({ item }: { item: ThreadListItem }) {
  const hasUnread = item.unread_count > 0;
  return (
    <Link
      href={`/threads/${item.id}`}
      className="ah-card block p-5 no-underline transition-colors hover:border-[var(--border-strong)]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2">
          {hasUnread && (
            <span
              aria-label="Có thư chưa đọc"
              className="inline-block h-2.5 w-2.5 rounded-full bg-[var(--accent-amber)]"
            />
          )}
          <span className="font-medium text-[var(--text-primary)]">{item.counterparty_label}</span>
          <span aria-hidden="true" className="text-[var(--text-muted)]">
            •
          </span>
          <span className="text-[var(--text-secondary)]">
            {THREAD_STATUS_LABELS[item.status] || item.status}
          </span>
          {item.thread_kind && THREAD_KIND_LABELS[item.thread_kind] && (
            <span className="rounded-full bg-[var(--accent-amber)]/14 px-2 py-0.5 text-[0.68rem] text-[var(--accent-amber)]">
              ✦ {THREAD_KIND_LABELS[item.thread_kind]}
            </span>
          )}
        </div>

        {item.last_delivered_at && (
          <span className="text-[var(--text-muted)]">{formatLocalDateTime(item.last_delivered_at)}</span>
        )}
      </div>

      <p className="font-editorial mt-2.5 line-clamp-2 text-sm leading-relaxed text-[var(--text-secondary)]">
        “{item.post_excerpt}”
      </p>
    </Link>
  );
}

export default function InboxPage() {
  const { markRestricted } = useAuth();
  const [items, setItems] = useState<ThreadListItem[]>([]);
  const [readyCapsules, setReadyCapsules] = useState(0);
  const [totalCapsules, setTotalCapsules] = useState(0);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const loadThreads = useCallback(
    async (cursor: string | null, append: boolean, silent = false) => {
      if (append) setLoadingMore(true);
      else if (!silent) setLoading(true);
      if (!silent) setError(null);

      try {
        const [res, capRes] = await Promise.all([
          api.listThreads({ cursor, limit: 50 }),
          api.listTimeCapsules(),
        ]);
        setItems((prev) => (append ? [...prev, ...res.items] : res.items));
        setNextCursor(res.next_cursor ?? null);
        setReadyCapsules(capRes.ready_count);
        setTotalCapsules(capRes.items.length);
      } catch (err) {
        if (err instanceof ApiError && err.code === "ACCOUNT_RESTRICTED") {
          markRestricted();
          return;
        }
        if (!silent) {
          setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
        }
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [markRestricted]
  );

  useEffect(() => {
    void loadThreads(null, false);
  }, [loadThreads]);

  // Poll every 60 seconds while tab is visible, pause automatically when hidden.
  useVisibilityPolling(() => loadThreads(null, false, true), 60_000, true);

  const waitingForMe = items.filter((t) => t.status === "pending" && t.role === "author");
  const activeExchanges = items.filter(
    (t) => t.status === "active" || (t.status === "pending" && t.role === "initiator")
  );
  const ended = items.filter(
    (t) => t.status === "closed" || t.status === "declined" || t.status === "blocked"
  );

  return (
    <AppShell>
      <section className="space-y-6">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div className="space-y-1">
            <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Hộp thư</h1>
            <p className="text-sm text-[var(--text-secondary)]">
              Những lá thư chậm đến theo nhịp riêng. Trang tự kiểm tra thư mới mỗi phút khi bạn đang mở tab.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Link href="/doors" className="ah-btn-secondary !min-h-9 !px-3.5 !text-xs">
              3 Cánh Cửa
            </Link>
            <Link href="/capsules" className="ah-btn-secondary !min-h-9 !px-4 !text-xs">
              Thư gửi tương lai{totalCapsules > 0 ? ` (${totalCapsules})` : ""}
              {readyCapsules > 0 && (
                <span className="ml-1.5 inline-block h-2 w-2 rounded-full bg-[var(--accent-amber)]" />
              )}
            </Link>
          </div>
        </header>

        {readyCapsules > 0 && (
          <Link
            href="/capsules"
            className="block rounded-2xl border border-[var(--accent-amber)]/50 bg-[var(--accent-amber)]/10 p-4 text-sm text-[var(--text-primary)] no-underline"
          >
            ✦ Bạn có <strong>{readyCapsules}</strong> lá thư gửi từ quá khứ đã đến ngày mở niêm phong. Bấm để đọc →
          </Link>
        )}

        <ErrorNotice error={error} onRetry={() => void loadThreads(null, false)} />

        {loading ? (
          <LoadingView label="Đang mở hộp thư..." />
        ) : items.length === 0 ? (
          <div className="ah-card p-8 text-center">
            <p className="font-editorial text-lg text-[var(--text-primary)]">
              Chưa có thư nào. Thư đến sẽ xuất hiện ở đây.
            </p>
            <p className="mt-2 text-sm text-[var(--text-secondary)]">
              Khi bài của bạn có câu chuyện song song, bạn có thể gửi một lá thư hồi đáp hoặc chờ ai đó viết cho bạn.
            </p>
          </div>
        ) : (
          <div className="space-y-7">
            {waitingForMe.length > 0 && (
              <div className="space-y-3">
                <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--accent-amber)]">
                  Chờ bạn trả lời
                </h2>
                <div className="space-y-3">
                  {waitingForMe.map((t) => (
                    <ThreadRow key={t.id} item={t} />
                  ))}
                </div>
              </div>
            )}

            {activeExchanges.length > 0 && (
              <div className="space-y-3">
                <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--text-secondary)]">
                  Đang trao đổi
                </h2>
                <div className="space-y-3">
                  {activeExchanges.map((t) => (
                    <ThreadRow key={t.id} item={t} />
                  ))}
                </div>
              </div>
            )}

            {ended.length > 0 && (
              <div className="space-y-3">
                <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                  Đã kết thúc
                </h2>
                <div className="space-y-3">
                  {ended.map((t) => (
                    <ThreadRow key={t.id} item={t} />
                  ))}
                </div>
              </div>
            )}

            {nextCursor && (
              <div className="pt-2 text-center">
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={() => void loadThreads(nextCursor, true)}
                  className="ah-btn-secondary"
                >
                  {loadingMore ? "Đang tải thêm..." : "Xem thêm"}
                </button>
              </div>
            )}
          </div>
        )}
      </section>
    </AppShell>
  );
}

