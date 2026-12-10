"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  api,
  ApiError,
  type DoorListResponse,
  type NightMood,
  type NightStatusResponse,
  type NightTicketResponse,
} from "@/lib/api";
import { useAuth } from "@/lib/context";
import { DOOR_STATUS_LABELS, formatCountdown, NIGHT_MOOD_COLORS } from "@/lib/copy";
import { useVisibilityPolling } from "@/lib/hooks";
import { AppShell } from "@/components/AppShell";
import { NightTicketCard } from "@/components/NightTicketCard";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

export default function TonightPage() {
  const { user, markRestricted } = useAuth();
  const [status, setStatus] = useState<NightStatusResponse | null>(null);
  const [ticket, setTicket] = useState<NightTicketResponse | null>(null);
  const [doors, setDoors] = useState<DoorListResponse | null>(null);
  const [countdown, setCountdown] = useState<number>(0);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [checkingIn, setCheckingIn] = useState<NightMood | null>(null);
  const [glowBusy, setGlowBusy] = useState(false);
  const [glowNotice, setGlowNotice] = useState<string | null>(null);
  const [showTicket, setShowTicket] = useState(false);

  const loadAll = useCallback(
    async (silent = false) => {
      if (!silent) {
        setLoading(true);
        setError(null);
      }
      try {
        const [stRes, tkRes, doorRes] = await Promise.all([
          api.getNightStatus(),
          api.getNightTicket(),
          api.listDoors(),
        ]);
        setStatus(stRes);
        setTicket(tkRes);
        setDoors(doorRes);
        setCountdown(stRes.seconds_until_change);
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
      }
    },
    [markRestricted]
  );

  useEffect(() => {
    void loadAll(false);
  }, [loadAll]);

  useVisibilityPolling(() => loadAll(true), 60_000, true);

  // Smooth local 1-second countdown tick between server syncs.
  useEffect(() => {
    const timer = window.setInterval(() => {
      setCountdown((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  const handleCheckin = async (mood: NightMood) => {
    if (checkingIn) return;
    setCheckingIn(mood);
    setError(null);
    try {
      const updated = await api.checkinNightMood(mood);
      setStatus(updated);
      const freshTicket = await api.getNightTicket();
      setTicket(freshTicket);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setCheckingIn(null);
    }
  };

  const handleSendGlow = async () => {
    if (glowBusy) return;
    setGlowBusy(true);
    setGlowNotice(null);
    setError(null);
    try {
      const res = await api.sendNightGlow();
      setGlowNotice(res.message);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setGlowBusy(false);
    }
  };

  const openDoorSessions =
    (doors?.sessions ?? []).filter(
      (s) => s.status === "active" || s.status === "waiting_match" || s.status === "completed"
    );

  const totalWindowSlots = 18;
  const litLights = status?.window_lights ?? [];

  return (
    <AppShell>
      <section className="space-y-6">
        <ErrorNotice error={error} onRetry={() => void loadAll(false)} />

        {loading || !status ? (
          <LoadingView label="Đang bật đèn Bưu Điện Đêm..." />
        ) : (
          <>
            {/* 1. Soft Curfew / Night Post Office Status Banner */}
            <header
              className={`rounded-3xl border p-6 sm:p-7 ${
                status.soft_curfew_active
                  ? "border-[var(--border-strong)] bg-[var(--bg-surface)]"
                  : "border-[var(--accent-amber)]/45 bg-gradient-to-br from-[var(--bg-surface)] via-[var(--bg-surface)] to-[rgba(224,173,103,0.12)]"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <span
                  className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium ${
                    status.soft_curfew_active
                      ? "bg-[var(--bg-elevated)] text-[var(--text-secondary)]"
                      : "bg-[var(--accent-amber)]/18 text-[var(--accent-amber)]"
                  }`}
                >
                  <span
                    className={`inline-block h-2 w-2 rounded-full ${
                      status.soft_curfew_active ? "bg-[var(--text-muted)]" : "bg-[var(--accent-amber)]"
                    }`}
                  />
                  {status.soft_curfew_active
                    ? `Nghỉ ngày (Khóa mềm) · ${status.local_time_label}`
                    : `Bưu Điện Đêm đang bật đèn · ${status.local_time_label}`}
                </span>

                <span className="font-mono text-xs text-[var(--text-muted)]">
                  {status.soft_curfew_active
                    ? `Bật đèn sau ${formatCountdown(countdown)}`
                    : `Đóng đèn sau ${formatCountdown(countdown)}`}
                </span>
              </div>

              <h1 className="font-editorial mt-4 text-2xl font-normal leading-snug sm:text-3xl">
                {status.soft_curfew_active
                  ? "Thành phố đang là ban ngày — nhưng hòm thư vẫn mở sẵn cho ca đêm nay."
                  : "Chào bạn ghé Bưu Điện Đêm."}
              </h1>

              <p className="mt-2 max-w-2xl text-sm leading-relaxed text-[var(--text-secondary)]">
                {status.soft_curfew_message}
              </p>

              <div className="mt-5 flex flex-wrap items-center gap-2.5">
                <Link href="/doors" className="ah-btn-primary">
                  Bước vào 3 Cánh Cửa
                  {doors && (doors.waiting_moods ?? []).length > 0 && (
                    <span className="ml-1.5 rounded-full bg-black/20 px-2 py-0.5 text-[0.7rem]">
                      Có người đang chờ
                    </span>
                  )}
                </Link>
                <Link href="/write?mode=unsent" className="ah-btn-secondary">
                  Viết Thư Thất Lạc
                </Link>
                <Link href="/bottle" className="ah-btn-ghost">
                  Mở Biển Đêm →
                </Link>
              </div>
            </header>

            {/* 2. Những ô cửa sổ còn sáng đèn — Anonymous Living Presence */}
            <div className="ah-card space-y-5 p-6 sm:p-7">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                    ✦ Những ô cửa sổ còn sáng đèn
                  </p>
                  <p className="text-sm text-[var(--text-secondary)]">{status.awake_label}</p>
                </div>
                {user?.email_verified && (
                  <button
                    type="button"
                    disabled={glowBusy}
                    onClick={() => void handleSendGlow()}
                    className="ah-btn-secondary !min-h-9 !px-3.5 !text-xs"
                  >
                    {glowBusy ? "Đang gửi..." : "✦ Gửi 1 tia ấm cho một ô cửa sổ"}
                  </button>
                )}
              </div>

              {/* Minimalist Midnight Apartment Skyline (pure CSS/SVG, zero user IDs) */}
              <div
                aria-label="Những ô cửa sổ sáng đèn ẩn danh đêm nay"
                className="grid grid-cols-6 gap-2.5 rounded-2xl border border-[var(--border-subtle)] bg-[#0b0e16] p-4 sm:grid-cols-9"
              >
                {Array.from({ length: totalWindowSlots }).map((_, idx) => {
                  const moodKey = litLights[idx];
                  const isLit = Boolean(moodKey);
                  const color = moodKey ? NIGHT_MOOD_COLORS[moodKey] || "#e0ad67" : undefined;
                  return (
                    <div
                      key={idx}
                      className="flex h-10 items-center justify-center rounded-lg border transition-all"
                      style={
                        isLit
                          ? {
                              borderColor: `${color}66`,
                              backgroundColor: `${color}22`,
                              boxShadow: `0 0 14px ${color}33`,
                            }
                          : {
                              borderColor: "rgba(255,255,255,0.06)",
                              backgroundColor: "rgba(255,255,255,0.02)",
                            }
                      }
                    >
                      <span
                        className="h-2.5 w-2.5 rounded-sm"
                        style={{
                          backgroundColor: isLit ? color : "rgba(255,255,255,0.07)",
                        }}
                      />
                    </div>
                  );
                })}
              </div>

              {(status.my_warmth_received ?? 0) > 0 && (
                <p className="rounded-xl border border-[var(--accent-amber)]/35 bg-[var(--accent-amber)]/10 px-4 py-2.5 text-xs text-[var(--accent-amber)]">
                  ✦ Đêm nay có người lạ cùng thức vừa gõ nhẹ cửa sổ gửi hơi ấm tới bạn (
                  {status.my_warmth_received} tia ấm).
                </p>
              )}

              {glowNotice && (
                <p role="status" className="rounded-xl bg-[var(--bg-elevated)] px-4 py-2.5 text-xs text-[var(--accent-sage)]">
                  {glowNotice}
                </p>
              )}

              {/* Check-in mood selector */}
              <div className="space-y-2.5 border-t border-[var(--border-subtle)] pt-4">
                <p className="text-xs text-[var(--text-muted)]">
                  Thắp sáng ô cửa sổ của bạn đêm nay (ẩn danh hoàn toàn):
                </p>
                <div className="flex flex-wrap gap-2">
                  {(status.mood_options ?? []).map((m) => {
                    const active = status.my_mood === m.key;
                    return (
                      <button
                        key={m.key}
                        type="button"
                        disabled={checkingIn !== null}
                        aria-pressed={active}
                        onClick={() => void handleCheckin(m.key)}
                        className={active ? "ah-btn-primary !min-h-9 !px-3.5 !text-xs" : "ah-btn-secondary !min-h-9 !px-3.5 !text-xs"}
                      >
                        {m.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>

            {/* 3. Active 3 Blind Doors Spotlight */}
            <div className="ah-card space-y-4 p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                    ✦ 3 Cánh Cửa Trong Bóng Tối
                  </p>
                  <p className="mt-1 text-sm text-[var(--text-secondary)]">
                    Cùng một người lạ đi qua 3 vòng câu hỏi sâu dần — cả hai gửi xong mới đồng thời mở khóa.
                  </p>
                </div>
                <Link href="/doors" className="ah-btn-secondary !min-h-9 !px-4 !text-xs">
                  {openDoorSessions.length > 0 ? "Xem tất cả cánh cửa" : "Mở Cánh cửa I"}
                </Link>
              </div>

              {openDoorSessions.length > 0 && (
                <div className="space-y-2.5">
                  {openDoorSessions.slice(0, 3).map((s) => (
                    <Link
                      key={s.id}
                      href={`/doors/${s.id}`}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 px-4 py-3.5 no-underline transition-colors hover:border-[var(--accent-amber)]/50"
                    >
                      <div className="space-y-0.5">
                        <p className="text-sm font-medium text-[var(--text-primary)]">
                          {s.journey_title} · <span className="text-[var(--accent-amber)]">{s.mood_label}</span>
                        </p>
                        <p className="text-xs text-[var(--text-secondary)]">
                          {s.partner_waiting_on_me
                            ? `✦ Người lạ đang chờ bạn trả lời để mở khóa Cánh cửa ${s.current_round}`
                            : s.needs_my_turn
                            ? `Đến lượt bạn ở Cánh cửa ${s.current_round}`
                            : DOOR_STATUS_LABELS[s.status] || s.status}
                        </p>
                      </div>
                      <span className="text-xs text-[var(--accent-amber)]">Mở →</span>
                    </Link>
                  ))}
                </div>
              )}
            </div>

            {/* 4. Night Ticket (Shareable Local PNG) */}
            {ticket && (
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <p className="text-xs uppercase tracking-[0.16em] text-[var(--text-muted)]">
                    Kỷ niệm ca đêm của bạn
                  </p>
                  <button
                    type="button"
                    onClick={() => setShowTicket((prev) => !prev)}
                    className="ah-btn-ghost !min-h-8 !px-3 !text-xs"
                  >
                    {showTicket ? "Thu gọn Vé Đêm" : "Xem & Tải Vé Đêm (PNG)"}
                  </button>
                </div>
                {showTicket && <NightTicketCard ticket={ticket} />}
              </div>
            )}
          </>
        )}
      </section>
    </AppShell>
  );
}
