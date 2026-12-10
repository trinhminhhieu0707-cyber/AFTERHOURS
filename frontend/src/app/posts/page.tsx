"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api, ApiError, type PostMineItem, type PostStatus } from "@/lib/api";
import { formatLocalDate, POST_STATUS_LABELS, POST_TYPE_LABELS } from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

const FILTER_OPTIONS: ReadonlyArray<{ value: PostStatus | ""; label: string }> = [
  { value: "", label: "Tất cả" },
  { value: "published", label: "Đã đăng" },
  { value: "in_review", label: "Đang xem xét" },
  { value: "rejected", label: "Chưa thể đăng" },
];

export default function MyPostsPage() {
  const [statusFilter, setStatusFilter] = useState<PostStatus | "">("");
  const [items, setItems] = useState<PostMineItem[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const loadPosts = useCallback(
    async (cursor: string | null, append: boolean) => {
      if (append) setLoadingMore(true);
      else setLoading(true);
      setError(null);

      try {
        const res = await api.listMyPosts({
          status: statusFilter,
          cursor,
          limit: 20,
        });
        setItems((prev) => (append ? [...prev, ...res.items] : res.items));
        setNextCursor(res.next_cursor ?? null);
      } catch (err) {
        setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [statusFilter]
  );

  useEffect(() => {
    void loadPosts(null, false);
  }, [loadPosts]);

  return (
    <AppShell>
      <section className="space-y-6">
        <header className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Bài của tôi</h1>
            <p className="mt-1 text-sm text-[var(--text-secondary)]">
              Những câu chuyện và lá thư bạn đã viết trên AFTERHOURS.
            </p>
          </div>
          <Link href="/write" className="ah-btn-primary">
            Viết bài mới
          </Link>
        </header>

        <div role="tablist" aria-label="Lọc theo trạng thái" className="flex flex-wrap gap-2">
          {FILTER_OPTIONS.map((opt) => {
            const active = statusFilter === opt.value;
            return (
              <button
                key={opt.value || "all"}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setStatusFilter(opt.value)}
                className={`min-h-9 rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "border-[var(--accent-amber)] bg-[var(--accent-amber)]/14 text-[var(--accent-amber)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>

        <ErrorNotice error={error} onRetry={() => void loadPosts(null, false)} />

        {loading ? (
          <LoadingView label="Đang tải các bài viết của bạn..." />
        ) : items.length === 0 ? (
          <div className="ah-card p-8 text-center">
            <p className="font-editorial text-lg text-[var(--text-primary)]">
              Chưa có bài viết nào ở đây.
            </p>
            <p className="mt-2 text-sm text-[var(--text-secondary)]">
              Khi nào bạn muốn viết xuống điều gì đó, không gian này luôn sẵn sàng.
            </p>
            <div className="mt-5">
              <Link href="/write" className="ah-btn-secondary">
                Bắt đầu viết
              </Link>
            </div>
          </div>
        ) : (
          <div className="space-y-3.5">
            {items.map((item) => {
              const statusLabel = POST_STATUS_LABELS[item.status];
              return (
                <Link
                  key={item.id}
                  href={`/posts/${item.id}`}
                  className="ah-card block p-5 no-underline transition-colors hover:border-[var(--border-strong)]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                    <div className="flex items-center gap-2">
                      <span>{POST_TYPE_LABELS[item.type] || item.type}</span>
                      <span aria-hidden="true">•</span>
                      <span>{formatLocalDate(item.created_at)}</span>
                    </div>
                    {statusLabel && (
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-[0.72rem] ${
                          item.status === "published"
                            ? "bg-[var(--accent-sage)]/14 text-[var(--accent-sage)]"
                            : "bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                        }`}
                      >
                        {statusLabel}
                      </span>
                    )}
                  </div>

                  <p className="font-editorial mt-3 line-clamp-3 text-base leading-relaxed text-[var(--text-primary)]">
                    {item.excerpt}
                  </p>
                </Link>
              );
            })}

            {nextCursor && (
              <div className="pt-2 text-center">
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={() => void loadPosts(nextCursor, true)}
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

