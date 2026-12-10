"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/context";
import { LoadingView, RestrictedAccountView } from "@/components/SystemStates";

export default function VerifyPendingPage() {
  const router = useRouter();
  const { user, loading, restricted, refresh, logout } = useAuth();
  const [checking, setChecking] = useState(false);
  const [checkedNote, setCheckedNote] = useState<string | null>(null);

  useEffect(() => {
    if (loading || restricted) return;
    if (!user) {
      router.replace("/login");
      return;
    }
    if (user.email_verified) {
      router.replace("/write");
    }
  }, [loading, user, restricted, router]);

  if (loading) {
    return (
      <main className="ah-container">
        <LoadingView label="Đang kiểm tra trạng thái tài khoản..." />
      </main>
    );
  }

  if (restricted) {
    return (
      <RestrictedAccountView
        onLogout={async () => {
          await logout();
          router.replace("/login");
        }}
      />
    );
  }

  if (!user) {
    return (
      <main className="ah-container">
        <LoadingView label="Đang chuyển hướng..." />
      </main>
    );
  }

  const handleRecheck = async () => {
    setChecking(true);
    setCheckedNote(null);
    const updated = await refresh();
    setChecking(false);
    if (updated?.email_verified) {
      router.replace("/write");
    } else {
      setCheckedNote("Tài khoản vẫn đang chờ người vận hành xác nhận. Bạn có thể kiểm tra lại sau ít phút.");
    }
  };

  return (
    <main className="ah-container py-12">
      <section className="ah-card mx-auto max-w-lg space-y-5 p-6 sm:p-8">
        <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">AFTERHOURS</p>
        <h1 className="font-editorial text-2xl font-normal">Đang chờ xác nhận tài khoản</h1>
        <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
          Tài khoản của bạn đang chờ người vận hành xác nhận. Bạn sẽ dùng được ngay khi xác nhận xong.
        </p>

        {checkedNote && (
          <p role="status" className="rounded-xl bg-[var(--bg-elevated)] px-4 py-3 text-xs text-[var(--text-secondary)]">
            {checkedNote}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-3 pt-2">
          <button
            type="button"
            disabled={checking}
            onClick={() => void handleRecheck()}
            className="ah-btn-primary"
          >
            {checking ? "Đang kiểm tra..." : "Kiểm tra lại"}
          </button>
          <button
            type="button"
            onClick={async () => {
              await logout();
              router.replace("/login");
            }}
            className="ah-btn-secondary"
          >
            Đăng xuất
          </button>
        </div>
      </section>
    </main>
  );
}

