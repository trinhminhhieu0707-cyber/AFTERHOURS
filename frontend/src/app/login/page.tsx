"use client";

import React, { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { DemoLoginButton } from "@/components/DemoLoginButton";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

function safeNextPath(raw: string | null): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//")) return "/tonight";
  return raw;
}

function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { refresh } = useAuth();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await api.login({ email: email.trim(), password });
      const me = await refresh();
      if (me && !me.email_verified) {
        router.replace("/verify-pending");
      } else {
        router.replace(safeNextPath(searchParams.get("next")));
      }
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="ah-container py-8 sm:py-12">
      <div className="mb-6 flex items-center justify-between">
        <Link href="/" className="font-editorial text-lg tracking-[0.12em] no-underline">
          AFTERHOURS
        </Link>
        <Link href="/register" className="ah-btn-ghost">
          Đăng ký
        </Link>
      </div>

      <section className="ah-card mx-auto max-w-lg p-6 sm:p-8">
        <h1 className="font-editorial text-2xl font-normal">Đăng nhập</h1>
        <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
          Chào mừng bạn quay lại.
        </p>

        <form onSubmit={handleSubmit} className="mt-6 space-y-5">
          <div className="space-y-1.5">
            <label htmlFor="login-email" className="block text-sm font-medium">
              Email
            </label>
            <input
              id="login-email"
              name="email"
              type="email"
              required
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="ah-input"
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="login-password" className="block text-sm font-medium">
              Mật khẩu
            </label>
            <div className="relative">
              <input
                id="login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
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

          <ErrorNotice error={error} context="login" />

          <button type="submit" disabled={submitting} className="ah-btn-primary w-full">
            {submitting ? "Đang đăng nhập..." : "Đăng nhập"}
          </button>

          <DemoLoginButton variant="secondary" />

          <div className="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs text-[var(--text-secondary)]">
            <Link href="/forgot-password" className="hover:text-[var(--text-primary)]">
              Quên mật khẩu?
            </Link>
            <Link href="/reset-password" className="hover:text-[var(--text-primary)]">
              Đã có mã đặt lại mật khẩu
            </Link>
          </div>
        </form>
      </section>
    </main>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <main className="ah-container">
          <LoadingView />
        </main>
      }
    >
      <LoginForm />
    </Suspense>
  );
}

