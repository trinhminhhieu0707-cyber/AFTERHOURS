"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  api,
  ApiError,
  type DoorListResponse,
  type DoorLobbyJourneyPreview,
  type SupportResourcesResponse,
} from "@/lib/api";
import { useAuth } from "@/lib/context";
import { DOOR_STATUS_LABELS } from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

const MAX_DOOR_CHARS = 1_500;

export default function BlindDoorsLobbyPage() {
  const router = useRouter();
  const { markRestricted } = useAuth();

  const [data, setData] = useState<DoorListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | string | null>(null);

  // Selected journey for immediate Door 1 entry (strictly in-memory draft).
  const [selected, setSelected] = useState<DoorLobbyJourneyPreview | null>(null);
  const [answer, setAnswer] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [crisisSupport, setCrisisSupport] = useState<SupportResourcesResponse | null>(null);

  const loadLobby = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listDoors();
      setData(res);
    } catch (err) {
      if (err instanceof ApiError && err.code === "ACCOUNT_RESTRICTED") {
        markRestricted();
        return;
      }
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setLoading(false);
    }
  }, [markRestricted]);

  useEffect(() => {
    void loadLobby();
  }, [loadLobby]);

  const handleEnterDoor = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selected) return;
    const trimmed = answer.trim();
    if (!trimmed) {
      setError("Hãy viết vài dòng thật lòng trước khi bước qua Cánh cửa I nhé.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setCrisisSupport(null);
    try {
      const res = await api.enterDoors(selected.mood_tag, trimmed);
      if (res.outcome === "crisis") {
        setCrisisSupport(res.support ?? null);
        setAnswer("");
        return;
      }
      if (res.session) {
        setAnswer("");
        router.push(`/doors/${res.session.id}`);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "EMAIL_NOT_VERIFIED") {
          router.replace("/verify-pending");
          return;
        }
        if (err.code === "ACCOUNT_RESTRICTED") {
          markRestricted();
          return;
        }
        setError(err);
      } else {
        setError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AppShell requireVerified>
      <section className="space-y-6">
        <header className="space-y-1.5">
          <Link href="/tonight" className="ah-btn-ghost !px-0 !text-xs">
            ← Về Đêm nay
          </Link>
          <h1 className="font-editorial text-2xl font-normal sm:text-3xl">
            3 Cánh Cửa Trong Bóng Tối
          </h1>
          <p className="max-w-2xl text-sm leading-relaxed text-[var(--text-secondary)]">
            Không còn cảnh chào hỏi gượng gạo. Bạn trả lời ngay Cánh cửa I — khi có một người lạ cùng tâm trạng gửi câu
            trả lời, cả hai sẽ <strong>đồng thời mở khóa</strong> câu trả lời của nhau qua 3 vòng sâu dần.
          </p>
        </header>

        {crisisSupport && (
          <SupportBox
            payload={crisisSupport}
            variant="prominent"
            heading="Bạn không phải đi qua lúc này một mình"
          />
        )}

        <ErrorNotice error={error} />

        {loading || !data ? (
          <LoadingView label="Đang mở hành lang đêm..." />
        ) : (
          <>
            {/* Ongoing / past journeys */}
            {(data.sessions ?? []).length > 0 && (
              <div className="space-y-3">
                <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--accent-amber)]">
                  Hành trình của bạn
                </h2>
                <div className="space-y-2.5">
                  {(data.sessions ?? []).map((s) => (
                    <Link
                      key={s.id}
                      href={`/doors/${s.id}`}
                      className={`ah-card flex flex-wrap items-center justify-between gap-3 p-4 no-underline transition-colors hover:border-[var(--border-strong)] ${
                        s.partner_waiting_on_me ? "border-[var(--accent-amber)]/55" : ""
                      }`}
                    >
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-[var(--text-primary)]">{s.journey_title}</span>
                          <span className="rounded-full bg-[var(--bg-elevated)] px-2.5 py-0.5 text-[0.7rem] text-[var(--accent-amber)]">
                            {s.mood_label}
                          </span>
                        </div>
                        <p className="text-xs text-[var(--text-secondary)]">
                          {s.partner_waiting_on_me
                            ? `✦ Người lạ đã trả lời — đến lượt bạn để mở khóa Cánh cửa ${s.current_round}`
                            : s.needs_my_turn
                            ? `Đang ở Cánh cửa ${s.current_round} (chờ lượt bạn)`
                            : DOOR_STATUS_LABELS[s.status] || s.status}
                        </p>
                      </div>
                      <span className="text-xs font-medium text-[var(--accent-amber)]">Bước vào →</span>
                    </Link>
                  ))}
                </div>
              </div>
            )}

            {/* Selected Door 1 immediate composer */}
            {selected && (
              <form
                onSubmit={handleEnterDoor}
                className="ah-card space-y-5 border-[var(--accent-amber)]/50 p-6 sm:p-7"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                      Cánh cửa I · {selected.mood_label}
                    </p>
                    <h2 className="font-editorial mt-1.5 text-xl font-normal text-[var(--text-primary)]">
                      “{selected.door_1_question}”
                    </h2>
                    <p className="mt-1 text-xs text-[var(--text-secondary)]">{selected.door_1_hint}</p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setSelected(null);
                      setError(null);
                    }}
                    className="ah-btn-ghost !min-h-8 !px-2.5 !text-xs"
                  >
                    Đổi cánh cửa
                  </button>
                </div>

                {selected.has_waiting_stranger && (
                  <p className="rounded-xl border border-[var(--accent-amber)]/40 bg-[var(--accent-amber)]/10 px-4 py-2.5 text-xs text-[var(--accent-amber)]">
                    ✦ Đang có một người lạ chờ sẵn ở cánh cửa này — gửi câu trả lời của bạn để mở khóa Cánh cửa I ngay
                    lập tức!
                  </p>
                )}

                <div className="space-y-2">
                  <label htmlFor="door-1-input" className="sr-only">
                    Câu trả lời Cánh cửa I
                  </label>
                  <textarea
                    id="door-1-input"
                    rows={5}
                    maxLength={MAX_DOOR_CHARS}
                    value={answer}
                    onChange={(e) => setAnswer(e.target.value)}
                    placeholder="Viết vài dòng thật lòng của bạn... (tuyệt đối không để lại SĐT, email hay mạng xã hội)"
                    className="ah-input font-editorial min-h-[140px] resize-y !p-4 !text-[1.03rem] !leading-[1.8]"
                  />
                  <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
                    <span>Qua bộ lọc an toàn tức thì · Mở khóa ngay khi cả hai đã gửi.</span>
                    <span>
                      {answer.length} / {MAX_DOOR_CHARS}
                    </span>
                  </div>
                </div>

                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={submitting || !answer.trim()}
                    className="ah-btn-primary"
                  >
                    {submitting
                      ? "Đang mở cánh cửa..."
                      : selected.has_waiting_stranger
                      ? "Gửi & Mở khóa Cánh cửa I ngay"
                      : "Gửi & Đặt trước Cánh cửa I"}
                  </button>
                </div>
              </form>
            )}

            {/* 6 Mood Doors Grid */}
            <div className="space-y-3">
              <h2 className="text-xs font-medium uppercase tracking-[0.14em] text-[var(--text-muted)]">
                Chọn tâm trạng đêm nay để bước vào
              </h2>
              <div className="grid gap-3.5 sm:grid-cols-2">
                {(data.journeys ?? []).map((j) => {
                  const isPicked = selected?.mood_tag === j.mood_tag;
                  return (
                    <button
                      key={j.mood_tag}
                      type="button"
                      onClick={() => {
                        setSelected(j);
                        setError(null);
                        setCrisisSupport(null);
                      }}
                      className={`ah-card flex flex-col justify-between gap-3 p-5 text-left transition-all ${
                        isPicked
                          ? "border-[var(--accent-amber)] bg-[var(--accent-amber)]/10"
                          : j.has_waiting_stranger
                          ? "border-[var(--accent-amber)]/45 hover:border-[var(--accent-amber)]"
                          : "hover:border-[var(--border-strong)]"
                      }`}
                    >
                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-editorial text-lg text-[var(--text-primary)]">
                            {j.mood_label}
                          </span>
                          {j.has_waiting_stranger && (
                            <span className="rounded-full bg-[var(--accent-amber)]/18 px-2.5 py-0.5 text-[0.68rem] font-medium text-[var(--accent-amber)]">
                              ✦ Có người đang chờ
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-[var(--text-secondary)]">{j.short_desc}</p>
                      </div>
                      <p className="border-t border-[var(--border-subtle)] pt-2.5 text-xs italic text-[var(--text-muted)]">
                        “{j.door_1_question}”
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>
          </>
        )}
      </section>
    </AppShell>
  );
}
