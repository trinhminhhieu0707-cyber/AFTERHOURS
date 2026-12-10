"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  api,
  ApiError,
  type TimeCapsuleDetailResponse,
  type TimeCapsuleSummary,
} from "@/lib/api";
import { formatLocalDate, formatLocalDateTime } from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

export default function TimeCapsulesPage() {
  const [items, setItems] = useState<TimeCapsuleSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);

  const [selected, setSelected] = useState<TimeCapsuleDetailResponse | null>(null);
  const [openingId, setOpeningId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const loadCapsules = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listTimeCapsules();
      setItems(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadCapsules();
  }, [loadCapsules]);

  const handleOpen = async (id: string) => {
    setOpeningId(id);
    setError(null);
    try {
      const detail = await api.getTimeCapsule(id);
      setSelected(detail);
      await loadCapsules();
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setOpeningId(null);
    }
  };

  const handleDelete = async (id: string) => {
    setDeletingId(id);
    setError(null);
    try {
      await api.deleteTimeCapsule(id);
      if (selected?.id === id) setSelected(null);
      setItems((prev) => prev.filter((c) => c.id !== id));
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <AppShell>
      <section className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <Link href="/inbox" className="ah-btn-ghost !px-0">
            ← Về Hộp thư
          </Link>
          <Link href="/write" className="ah-btn-primary !min-h-9 !px-4 !text-xs">
            Viết thư gửi tương lai
          </Link>
        </div>

        <header className="space-y-1.5">
          <h1 className="font-editorial text-2xl font-normal sm:text-3xl">
            Thư gửi chính mình tương lai
          </h1>
          <p className="text-sm text-[var(--text-secondary)]">
            Những lá thư riêng tư chỉ một mình bạn đọc. Trước ngày hẹn mở, nội dung luôn được giữ kín.
          </p>
        </header>

        <ErrorNotice error={error} onRetry={() => void loadCapsules()} />

        {selected && (
          <article className="ah-card space-y-4 border-[var(--accent-amber)]/40 p-6 sm:p-8">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border-subtle)] pb-4">
              <div>
                <p className="text-xs uppercase tracking-[0.14em] text-[var(--accent-amber)]">
                  {selected.is_unlocked ? "Đã mở niêm phong" : "Đang niêm phong"}
                </p>
                <h2 className="font-editorial mt-1 text-xl font-normal">
                  {selected.title || `Lá thư gửi sau ${selected.delay_days} ngày`}
                </h2>
                <p className="mt-1 text-xs text-[var(--text-muted)]">
                  Viết lúc {formatLocalDateTime(selected.created_at)} • Ngày hẹn mở:{" "}
                  {formatLocalDateTime(selected.deliver_at)}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                className="ah-btn-ghost !min-h-8 !px-3 !text-xs"
              >
                Đóng
              </button>
            </div>

            {selected.is_unlocked && selected.content ? (
              <div className="ah-reading-prose">{selected.content}</div>
            ) : (
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                Lá thư này vẫn đang được niêm phong. Hãy quay lại vào ngày{" "}
                <strong>{formatLocalDate(selected.deliver_at)}</strong> để mở ra đọc nhé.
              </p>
            )}
          </article>
        )}

        {loading ? (
          <LoadingView label="Đang tải các lá thư tương lai..." />
        ) : items.length === 0 ? (
          <div className="ah-card space-y-3 p-8 text-center">
            <p className="font-editorial text-lg text-[var(--text-primary)]">
              Bạn chưa niêm phong lá thư nào cho tương lai.
            </p>
            <p className="mx-auto max-w-md text-sm text-[var(--text-secondary)]">
              Ở trang Viết, hãy chọn mục «Gửi chính mình tương lai» để gửi một lời nhắn cho bản thân sau 7, 30 hoặc 90
              ngày.
            </p>
            <div className="pt-2">
              <Link href="/write" className="ah-btn-secondary">
                Viết lá thư đầu tiên
              </Link>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            {items.map((cap) => {
              const readyUnopened = cap.is_unlocked && !cap.opened_at;
              return (
                <div
                  key={cap.id}
                  className="ah-card flex flex-wrap items-center justify-between gap-4 p-5"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      {readyUnopened && (
                        <span className="rounded-full bg-[var(--accent-amber)]/18 px-2.5 py-0.5 text-[0.7rem] font-medium text-[var(--accent-amber)]">
                          Đã đến ngày mở
                        </span>
                      )}
                      <span className="font-editorial text-base text-[var(--text-primary)]">
                        {cap.title || `Lá thư gửi sau ${cap.delay_days} ngày`}
                      </span>
                    </div>
                    <p className="text-xs text-[var(--text-muted)]">
                      Viết ngày {formatLocalDate(cap.created_at)} •{" "}
                      {cap.is_unlocked
                        ? cap.opened_at
                          ? `Đã mở ngày ${formatLocalDate(cap.opened_at)}`
                          : "Sẵn sàng mở niêm phong"
                        : `Mở vào ngày ${formatLocalDate(cap.deliver_at)}`}
                    </p>
                  </div>

                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={openingId === cap.id}
                      onClick={() => void handleOpen(cap.id)}
                      className={cap.is_unlocked ? "ah-btn-primary !min-h-9 !px-4 !text-xs" : "ah-btn-secondary !min-h-9 !px-4 !text-xs"}
                    >
                      {openingId === cap.id
                        ? "Đang mở..."
                        : cap.is_unlocked
                        ? "Mở đọc"
                        : "Xem ngày mở"}
                    </button>
                    <button
                      type="button"
                      disabled={deletingId === cap.id}
                      onClick={() => void handleDelete(cap.id)}
                      className="ah-btn-ghost !min-h-9 !px-2.5 !text-xs text-[var(--accent-rose)]"
                    >
                      Xóa
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </AppShell>
  );
}

