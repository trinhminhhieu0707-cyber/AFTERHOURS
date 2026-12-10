"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { ErrorNotice } from "./SystemStates";

/**
 * Portfolio Live-Demo quick login button.
 * Renders NOTHING unless the backend explicitly reports `DEMO_MODE=true` (strictly forbidden in production).
 */
export function DemoLoginButton({ variant = "secondary" }: { variant?: "primary" | "secondary" }) {
  const router = useRouter();
  const { refresh } = useAuth();
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getDemoStatus()
      .then((res) => {
        if (!cancelled && res.demo_mode) {
          setEnabled(true);
        }
      })
      .catch(() => {
        // Silently stay hidden when demo-status is unavailable or disabled.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!enabled) return null;

  const handleDemoLogin = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.demoLogin();
      await refresh();
      router.replace("/tonight");
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <button
        type="button"
        disabled={busy}
        onClick={() => void handleDemoLogin()}
        className={variant === "primary" ? "ah-btn-primary w-full sm:w-auto" : "ah-btn-secondary w-full"}
      >
        {busy ? "Đang mở tài khoản Demo..." : "✦ Trải nghiệm nhanh (Tài khoản Demo)"}
      </button>
      <ErrorNotice error={error} context="login" />
    </div>
  );
}

