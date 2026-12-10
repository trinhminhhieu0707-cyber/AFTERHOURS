"use client";

import React, { useState } from "react";
import Link from "next/link";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { ErrorNotice } from "@/components/SystemStates";

export default function ResetPasswordPage() {
  const { refresh } = useAuth();
  const [token, setToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await api.resetPassword({
        token: token.trim(),
        new_password: newPassword,
      });
      await refresh();
      setDone(true);
      setToken("");
      setNewPassword("");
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

      <section className="ah-card mx-auto max-w-lg p-6 sm:p-8">
        <h1 className="font-editorial text-2xl font-normal">Đặt lại mật khẩu</h1>
        <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
          Mã đặt lại có hiệu lực trong 1 giờ. Sau khi đặt lại thành công, mọi phiên đăng nhập cũ sẽ bị thu hồi và bạn cần
          đăng nhập lại.
        </p>

        {done ? (
          <div className="mt-6 space-y-4">
            <p className="rounded-2xl border border-[var(--border-support)] bg-[var(--bg-support)] p-4 text-sm text-[var(--text-primary)]">
              Mật khẩu của bạn đã được cập nhật và các phiên đăng nhập cũ đã được đăng xuất. Bạn có thể đăng nhập bằng mật
              khẩu mới ngay bây giờ.
            </p>
            <Link href="/login" className="ah-btn-primary">
              Đến trang đăng nhập
            </Link>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="mt-6 space-y-5">
            <div className="space-y-1.5">
              <label htmlFor="rst-token" className="block text-sm font-medium">
                Mã đặt lại mật khẩu
              </label>
              <input
                id="rst-token"
                type="text"
                required
                autoComplete="off"
                spellCheck={false}
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder="Dán mã do người vận hành gửi"
                className="ah-input font-mono text-sm"
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="rst-password" className="block text-sm font-medium">
                Mật khẩu mới (từ 10 ký tự)
              </label>
              <div className="relative">
                <input
                  id="rst-password"
                  type={showPassword ? "text" : "password"}
                  required
                  minLength={10}
                  maxLength={128}
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="ah-input pr-16"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  className="absolute right-2 top-1/2 -translate-y-1/2 rounded-lg px-2.5 py-1 text-xs text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                >
                  {showPassword ? "Ẩn" : "Hiện"}
                </button>
              </div>
            </div>

            <ErrorNotice error={error} />

            <button type="submit" disabled={submitting} className="ah-btn-primary w-full">
              {submitting ? "Đang cập nhật..." : "Đặt lại mật khẩu"}
            </button>
          </form>
        )}
      </section>
    </main>
  );
}

