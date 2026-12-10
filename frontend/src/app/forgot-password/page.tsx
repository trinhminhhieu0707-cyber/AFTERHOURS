"use client";

import React, { useState } from "react";
import Link from "next/link";
import { api, ApiError } from "@/lib/api";
import { ErrorNotice } from "@/components/SystemStates";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await api.forgotPassword(email.trim());
      setSent(true);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="ah-container py-8 sm:py-12">
      <div className="mb-6">
        <Link href="/login" className="ah-btn-ghost !px-0">
          ← Quay lại đăng nhập
        </Link>
      </div>

      <section className="ah-card mx-auto max-w-lg space-y-5 p-6 sm:p-8">
        <h1 className="font-editorial text-2xl font-normal">Quên mật khẩu</h1>

        <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] p-4 text-sm leading-relaxed text-[var(--text-primary)]">
          Nếu cần đặt lại mật khẩu, hãy nhắn người vận hành để nhận mã đặt lại.
          <p className="mt-1.5 text-xs text-[var(--text-secondary)]">
            Trong giai đoạn thử nghiệm kín, hệ thống chưa gửi email tự động. Người vận hành sẽ cấp mã dùng một lần (hiệu
            lực 1 giờ) và không bao giờ biết hay đặt hộ mật khẩu của bạn.
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label htmlFor="fp-email" className="block text-sm text-[var(--text-secondary)]">
              Email tài khoản (tùy chọn gửi ghi nhận yêu cầu)
            </label>
            <input
              id="fp-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="ah-input"
            />
          </div>

          <ErrorNotice error={error} />

          {sent && (
            <p role="status" className="rounded-xl bg-[var(--bg-elevated)] px-4 py-3 text-sm text-[var(--text-secondary)]">
              Đã ghi nhận. Trong bản thử nghiệm kín, hệ thống không gửi email — vui lòng nhắn người vận hành để nhận mã
              đặt lại, rồi nhập ở trang Đặt lại mật khẩu.
            </p>
          )}

          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" disabled={submitting} className="ah-btn-secondary">
              {submitting ? "Đang gửi..." : "Ghi nhận yêu cầu"}
            </button>
            <Link href="/reset-password" className="ah-btn-primary">
              Nhập mã đặt lại mật khẩu
            </Link>
          </div>
        </form>
      </section>
    </main>
  );
}

