"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { extractErrorField, mapErrorCodeToMessage, TERMS_VERSION } from "@/lib/copy";
import { ErrorNotice } from "@/components/SystemStates";

export default function RegisterPage() {
  const router = useRouter();
  const { refresh } = useAuth();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [nickname, setNickname] = useState("");
  const [inviteCode, setInviteCode] = useState("");

  const [confirm18, setConfirm18] = useState(false);
  const [acceptTerms, setAcceptTerms] = useState(false);
  const [acceptPrivacy, setAcceptPrivacy] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiError | string | null>(null);
  const [errorField, setErrorField] = useState<string | null>(null);

  const handleInviteChange = (val: string) => {
    setInviteCode(val.replace(/\s+/g, "").toUpperCase());
    if (errorField === "invite_code") setErrorField(null);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setErrorField(null);

    if (!confirm18) {
      setErrorField("confirm_18");
      setError(mapErrorCodeToMessage("AGE_NOT_CONFIRMED"));
      return;
    }
    if (!acceptTerms || !acceptPrivacy) {
      setError("Vui lòng đánh dấu đồng ý Điều khoản sử dụng và Chính sách riêng tư trước khi tiếp tục.");
      return;
    }

    setSubmitting(true);
    try {
      await api.register({
        email: email.trim(),
        password,
        nickname: nickname.trim(),
        confirm_18: true,
        terms_version: TERMS_VERSION,
        invite_code: inviteCode ? inviteCode.replace(/\s+/g, "").toUpperCase() : null,
      });
      await refresh();
      router.replace("/verify-pending");
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err);
        const field = extractErrorField(err.details);
        if (err.code === "EMAIL_TAKEN") setErrorField("email");
        else if (err.code === "NICKNAME_TAKEN") setErrorField("nickname");
        else if (err.code === "AGE_NOT_CONFIRMED") setErrorField("confirm_18");
        else if (field) setErrorField(field);
      } else {
        setError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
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
        <Link href="/login" className="ah-btn-ghost">
          Đăng nhập
        </Link>
      </div>

      <section className="ah-card p-6 sm:p-8">
        <h1 className="font-editorial text-2xl font-normal">Đăng ký tham gia thử nghiệm kín</h1>
        <p className="mt-1.5 text-sm text-[var(--text-secondary)]">
          Dành cho người từ đủ 18 tuổi trở lên và có mã mời.
        </p>

        <form onSubmit={handleSubmit} className="mt-6 space-y-5" noValidate>
          <div className="space-y-1.5">
            <label htmlFor="reg-invite" className="block text-sm font-medium">
              Mã mời
            </label>
            <input
              id="reg-invite"
              name="invite_code"
              type="text"
              autoComplete="off"
              spellCheck={false}
              placeholder="AH-XXXX-XXXX"
              value={inviteCode}
              onChange={(e) => handleInviteChange(e.target.value)}
              aria-invalid={errorField === "invite_code"}
              className={`ah-input font-mono tracking-wider ${errorField === "invite_code" ? "ah-input-error" : ""}`}
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="reg-email" className="block text-sm font-medium">
              Email
            </label>
            <input
              id="reg-email"
              name="email"
              type="email"
              required
              autoComplete="email"
              placeholder="ban@example.com"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (errorField === "email") setErrorField(null);
              }}
              aria-invalid={errorField === "email"}
              className={`ah-input ${errorField === "email" ? "ah-input-error" : ""}`}
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="reg-password" className="block text-sm font-medium">
              Mật khẩu (từ 10 ký tự)
            </label>
            <div className="relative">
              <input
                id="reg-password"
                name="password"
                type={showPassword ? "text" : "password"}
                required
                minLength={10}
                maxLength={128}
                autoComplete="new-password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (errorField === "password") setErrorField(null);
                }}
                aria-invalid={errorField === "password"}
                className={`ah-input pr-16 ${errorField === "password" ? "ah-input-error" : ""}`}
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

          <div className="space-y-1.5">
            <label htmlFor="reg-nickname" className="block text-sm font-medium">
              Tên gọi (3–30 ký tự)
            </label>
            <input
              id="reg-nickname"
              name="nickname"
              type="text"
              required
              minLength={3}
              maxLength={30}
              autoComplete="nickname"
              placeholder="Ví dụ: dem_muon"
              value={nickname}
              onChange={(e) => {
                setNickname(e.target.value);
                if (errorField === "nickname") setErrorField(null);
              }}
              aria-invalid={errorField === "nickname"}
              className={`ah-input ${errorField === "nickname" ? "ah-input-error" : ""}`}
            />
            <p className="text-xs leading-relaxed text-[var(--text-muted)]">
              Tên gọi chỉ hiện khi bạn tắt chế độ ẩn danh ở một bài. Đừng dùng tên thật hay số liên lạc làm tên gọi.
            </p>
          </div>

          <fieldset className="space-y-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 p-4">
            <legend className="px-1 text-xs font-medium text-[var(--text-secondary)]">
              Xác nhận trước khi tham gia
            </legend>

            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                type="checkbox"
                checked={confirm18}
                onChange={(e) => {
                  setConfirm18(e.target.checked);
                  if (errorField === "confirm_18") setErrorField(null);
                }}
                className="mt-1 accent-[var(--accent-amber)]"
              />
              <span>Tôi xác nhận mình từ đủ 18 tuổi trở lên.</span>
            </label>

            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                type="checkbox"
                checked={acceptTerms}
                onChange={(e) => setAcceptTerms(e.target.checked)}
                className="mt-1 accent-[var(--accent-amber)]"
              />
              <span>
                Tôi đồng ý với{" "}
                <Link href="/terms" target="_blank" className="underline decoration-[var(--accent-amber)]">
                  Điều khoản sử dụng
                </Link>{" "}
                (phiên bản {TERMS_VERSION}).
              </span>
            </label>

            <label className="flex cursor-pointer items-start gap-3 text-sm">
              <input
                type="checkbox"
                checked={acceptPrivacy}
                onChange={(e) => setAcceptPrivacy(e.target.checked)}
                className="mt-1 accent-[var(--accent-amber)]"
              />
              <span>
                Tôi đã đọc{" "}
                <Link href="/privacy" target="_blank" className="underline decoration-[var(--accent-amber)]">
                  Chính sách riêng tư
                </Link>{" "}
                và hiểu rằng trong bản thử nghiệm kín, nội dung được người vận hành xem xét thủ công.
              </span>
            </label>
          </fieldset>

          <ErrorNotice error={error} context="register" />

          <button type="submit" disabled={submitting} className="ah-btn-primary w-full">
            {submitting ? "Đang tạo tài khoản..." : "Tạo tài khoản"}
          </button>
        </form>
      </section>
    </main>
  );
}

