"use client";

import React from "react";
import Link from "next/link";
import { ApiError } from "@/lib/api";
import { mapErrorCodeToMessage } from "@/lib/copy";
import { SupportBox } from "./SupportBox";

export function LoadingView({ label = "Đang tải..." }: { label?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-[40vh] flex-col items-center justify-center gap-3 py-12 text-center"
    >
      <span
        aria-hidden="true"
        className="h-5 w-5 animate-pulse rounded-full bg-[var(--accent-amber)]/60"
      />
      <p className="text-sm text-[var(--text-secondary)]">{label}</p>
    </div>
  );
}

export function NotFoundView({
  message = "Không tìm thấy nội dung này.",
  backHref = "/posts",
  backLabel = "Về bài của tôi",
}: {
  message?: string;
  backHref?: string;
  backLabel?: string;
}) {
  return (
    <section className="ah-card mx-auto my-10 max-w-lg p-7 text-center">
      <h1 className="font-editorial text-2xl font-normal text-[var(--text-primary)]">
        Không tìm thấy
      </h1>
      <p className="mt-2.5 text-sm leading-relaxed text-[var(--text-secondary)]">{message}</p>
      <div className="mt-6">
        <Link href={backHref} className="ah-btn-secondary">
          {backLabel}
        </Link>
      </div>
    </section>
  );
}

export function RestrictedAccountView({ onLogout }: { onLogout: () => Promise<void> }) {
  return (
    <main className="ah-container py-12">
      <section className="ah-card space-y-6 p-6 sm:p-8">
        <div className="space-y-2.5">
          <p className="text-xs uppercase tracking-[0.18em] text-[var(--text-muted)]">AFTERHOURS</p>
          <h1 className="font-editorial text-2xl font-normal text-[var(--text-primary)]">
            Tài khoản của bạn đang tạm dừng
          </h1>
          <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
            Tài khoản của bạn đang tạm dừng. Hãy liên hệ người vận hành nếu cần hỗ trợ.
          </p>
        </div>

        <SupportBox variant="prominent" />

        <div className="pt-2">
          <button type="button" onClick={() => void onLogout()} className="ah-btn-secondary">
            Đăng xuất
          </button>
        </div>
      </section>
    </main>
  );
}

export function ErrorNotice({
  error,
  context = "general",
  onRetry,
  customMessage,
}: {
  error: ApiError | string | null;
  context?: "post" | "thread" | "message" | "register" | "login" | "general";
  onRetry?: () => void;
  customMessage?: string;
}) {
  if (!error) return null;

  const isApiErr = error instanceof ApiError;
  const text =
    customMessage ||
    (isApiErr
      ? mapErrorCodeToMessage(error.code, {
          details: error.details,
          retryAfterSeconds: error.retryAfterSeconds,
          context,
        })
      : error);

  const showRequestId = isApiErr && error.requestId && (error.status >= 500 || error.status === 0);

  return (
    <div
      role="alert"
      className="rounded-2xl border border-[rgba(223,144,144,0.34)] bg-[rgba(223,144,144,0.08)] px-4 py-3.5 text-sm text-[var(--text-primary)]"
    >
      <p className="leading-relaxed">{text}</p>
      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-3">
        {onRetry && (
          <button type="button" onClick={onRetry} className="ah-btn-secondary !min-h-8 !px-3.5 !py-1 !text-xs">
            Thử lại
          </button>
        )}
        {showRequestId && (
          <span className="text-xs text-[var(--text-muted)]">
            Mã tham chiếu: <code>{error.requestId}</code>
          </span>
        )}
      </div>
    </div>
  );
}

