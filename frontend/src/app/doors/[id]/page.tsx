"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  api,
  ApiError,
  type DoorSessionDetailResponse,
  type ReportDoorRequest,
  type SupportResourcesResponse,
} from "@/lib/api";
import { useAuth } from "@/lib/context";
import { DOOR_STATUS_LABELS } from "@/lib/copy";
import { useVisibilityPolling } from "@/lib/hooks";
import { AppShell } from "@/components/AppShell";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice, LoadingView, NotFoundView } from "@/components/SystemStates";

const MAX_DOOR_CHARS = 1_500;

const DOOR_REPORT_REASONS: ReadonlyArray<{ value: ReportDoorRequest["reason"]; label: string }> = [
  { value: "harassment", label: "Quấy rối hoặc lời lẽ khó chịu" },
  { value: "privacy_leak", label: "Lộ thông tin liên hệ cá nhân" },
  { value: "hate", label: "Xúc phạm hoặc thù ghét" },
  { value: "sexual_content", label: "Nội dung tình dục không phù hợp" },
  { value: "self_harm", label: "Có dấu hiệu tự làm tổn thương" },
  { value: "spam", label: "Quảng cáo / rác" },
  { value: "other", label: "Lý do khác" },
];

export default function BlindDoorSessionPage() {
  const params = useParams<{ id: string }>();
  const sessionId = params.id;
  const router = useRouter();
  const { markRestricted } = useAuth();

  const [session, setSession] = useState<DoorSessionDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<ApiError | string | null>(null);

  // Strictly in-memory answer draft
  const [draft, setDraft] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [crisisSupport, setCrisisSupport] = useState<SupportResourcesResponse | null>(null);

  // Continue / close / block / report state
  const [continuing, setContinuing] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmAction, setConfirmAction] = useState<"close" | "block" | "report" | null>(null);
  const [reportReason, setReportReason] = useState<ReportDoorRequest["reason"]>("harassment");
  const [reportDetail, setReportDetail] = useState("");
  const [actionBusy, setActionBusy] = useState(false);

  const loadSession = useCallback(
    async (silent = false) => {
      if (!sessionId) return;
      if (!silent) {
        setError(null);
        setNotFound(false);
      }
      try {
        const res = await api.getDoorSession(sessionId);
        setSession(res);
      } catch (err) {
        if (err instanceof ApiError) {
          if (err.status === 404 || err.code === "NOT_FOUND") {
            setNotFound(true);
          } else if (err.code === "ACCOUNT_RESTRICTED") {
            markRestricted();
          } else if (!silent) {
            setError(err);
          }
        } else if (!silent) {
          setError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
        }
      } finally {
        setLoading(false);
      }
    },
    [sessionId, markRestricted]
  );

  useEffect(() => {
    setLoading(true);
    void loadSession(false);
  }, [loadSession]);

  // Poll gently every 15s while waiting for a stranger to match or unlock the next door.
  const shouldPoll =
    session !== null &&
    (session.status === "waiting_match" ||
      session.status === "active" ||
      (session.status === "completed" && session.my_want_continue && !session.converted_thread_id));
  useVisibilityPolling(() => loadSession(true), 15_000, shouldPoll);

  const handleSubmitRound = async (e: React.FormEvent, roundNo: 2 | 3) => {
    e.preventDefault();
    if (!sessionId) return;
    const trimmed = draft.trim();
    if (!trimmed) {
      setError("Hãy viết câu trả lời trước khi mở cánh cửa này nhé.");
      return;
    }

    setSubmitting(true);
    setError(null);
    setCrisisSupport(null);
    try {
      const res = await api.submitDoorAnswer(sessionId, roundNo, trimmed);
      if (res.outcome === "crisis") {
        setCrisisSupport(res.support ?? null);
        setDraft("");
        return;
      }
      if (res.session) {
        setSession(res.session);
        setDraft("");
      }
    } catch (err) {
      if (err instanceof ApiError) {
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

  const handleContinueToLetters = async () => {
    if (!sessionId || continuing) return;
    setContinuing(true);
    setError(null);
    try {
      const res = await api.continueDoorToLetters(sessionId);
      if (res.converted && res.converted_thread_id) {
        router.push(`/threads/${res.converted_thread_id}`);
        return;
      }
      await loadSession(false);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setContinuing(false);
    }
  };

  const handleSafetyAction = async () => {
    if (!sessionId || !confirmAction) return;
    setActionBusy(true);
    setError(null);
    try {
      if (confirmAction === "close") {
        await api.closeDoorSession(sessionId);
      } else if (confirmAction === "block") {
        await api.blockDoorPartner(sessionId);
      } else if (confirmAction === "report") {
        await api.reportDoorPartner(sessionId, {
          reason: reportReason,
          detail: reportDetail.trim() ? reportDetail.trim() : null,
        });
      }
      setConfirmAction(null);
      await loadSession(false);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setActionBusy(false);
    }
  };

  const isClosed =
    session !== null &&
    (session.status === "closed" || session.status === "blocked" || session.status === "expired");

  return (
    <AppShell requireVerified>
      {loading ? (
        <LoadingView label="Đang mở cánh cửa..." />
      ) : notFound ? (
        <NotFoundView message="Không tìm thấy hành trình này." backHref="/doors" backLabel="Về 3 Cánh Cửa" />
      ) : session ? (
        <section className="space-y-6">
          <div className="flex items-center justify-between gap-3">
            <Link href="/doors" className="ah-btn-ghost !px-0">
              ← 3 Cánh Cửa
            </Link>

            {!isClosed && session.status !== "converted" && (
              <div className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                  onClick={() => setMenuOpen((prev) => !prev)}
                  className="ah-btn-ghost"
                >
                  An toàn •••
                </button>
                {menuOpen && (
                  <div
                    role="menu"
                    className="ah-card absolute right-0 z-20 mt-1.5 w-60 space-y-1 p-2 shadow-xl"
                  >
                    <button
                      type="button"
                      role="menuitem"
                      onClick={() => {
                        setMenuOpen(false);
                        setConfirmAction("close");
                      }}
                      className="w-full rounded-xl px-3 py-2.5 text-left text-sm text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
                    >
                      Khép lại hành trình này
                    </button>
                    {session.status !== "waiting_match" && (
                      <>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setMenuOpen(false);
                            setConfirmAction("report");
                          }}
                          className="w-full rounded-xl px-3 py-2.5 text-left text-sm text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
                        >
                          Báo cáo & rời đi ngay
                        </button>
                        <button
                          type="button"
                          role="menuitem"
                          onClick={() => {
                            setMenuOpen(false);
                            setConfirmAction("block");
                          }}
                          className="w-full rounded-xl px-3 py-2.5 text-left text-sm text-[var(--accent-rose)] hover:bg-[var(--bg-elevated)]"
                        >
                          Chặn người này
                        </button>
                      </>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>

          <header className="ah-card space-y-2 p-6">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                ✦ {session.mood_label}
              </span>
              <span className="rounded-full bg-[var(--bg-elevated)] px-3 py-0.5 text-[var(--text-secondary)]">
                {DOOR_STATUS_LABELS[session.status] || session.status}
              </span>
            </div>
            <h1 className="font-editorial text-2xl font-normal">{session.journey_title}</h1>
            <p className="text-xs text-[var(--text-muted)]">
              Câu trả lời của đối phương chỉ hiện ra khi cả hai bạn cùng bấm gửi ở từng cánh cửa.
            </p>
          </header>

          {confirmAction && (
            <div className="rounded-2xl border border-[rgba(223,144,144,0.34)] bg-[rgba(223,144,144,0.08)] p-5 space-y-4">
              {confirmAction === "report" ? (
                <>
                  <p className="text-sm font-medium text-[var(--text-primary)]">
                    Báo cáo nội dung không phù hợp và rời khỏi hành trình này
                  </p>
                  <select
                    value={reportReason}
                    onChange={(e) => setReportReason(e.target.value as ReportDoorRequest["reason"])}
                    className="ah-input !min-h-10 !text-sm"
                  >
                    {DOOR_REPORT_REASONS.map((r) => (
                      <option key={r.value} value={r.value}>
                        {r.label}
                      </option>
                    ))}
                  </select>
                  <textarea
                    rows={3}
                    maxLength={800}
                    value={reportDetail}
                    onChange={(e) => setReportDetail(e.target.value)}
                    placeholder="Ghi chú thêm cho người vận hành (không bắt buộc)..."
                    className="ah-input !text-sm"
                  />
                </>
              ) : (
                <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                  {confirmAction === "close"
                    ? "Hành trình 3 Cánh Cửa này sẽ khép lại nhẹ nhàng."
                    : "Hành trình sẽ khép lại ngay lập tức và hai bạn sẽ không còn gặp nhau trong AFTERHOURS nữa."}
                </p>
              )}
              <div className="flex flex-wrap gap-2.5">
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => void handleSafetyAction()}
                  className={confirmAction === "close" ? "ah-btn-primary" : "ah-btn-danger"}
                >
                  {actionBusy ? "Đang xử lý..." : "Xác nhận"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmAction(null)}
                  className="ah-btn-secondary"
                >
                  Quay lại
                </button>
              </div>
            </div>
          )}

          {crisisSupport && (
            <SupportBox
              payload={crisisSupport}
              variant="prominent"
              heading="Bạn không phải đi qua lúc này một mình"
            />
          )}

          <ErrorNotice error={error} />

          {/* 3 Doors vertical timeline */}
          <div className="space-y-5">
            {session.rounds.map((r) => {
              const isFuture =
                session.status === "waiting_match"
                  ? r.round_no > 1
                  : r.round_no > session.current_round && !r.unlocked;
              const isCurrentOpen =
                session.status === "active" &&
                r.round_no === session.current_round &&
                r.my_answer === null &&
                (r.round_no === 2 || r.round_no === 3);

              return (
                <article
                  key={r.round_no}
                  className={`ah-card space-y-4 p-6 ${
                    isFuture
                      ? "opacity-55"
                      : r.unlocked
                      ? "border-[var(--accent-sage)]/40"
                      : r.partner_submitted && !r.my_answer
                      ? "border-[var(--accent-amber)]/65"
                      : ""
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="uppercase tracking-[0.14em] text-[var(--accent-amber)]">
                      {r.title}
                    </span>
                    <span className="text-[var(--text-muted)]">
                      {r.unlocked
                        ? "✦ Đã cùng mở khóa"
                        : isFuture
                        ? "Chưa mở"
                        : r.partner_submitted && !r.my_answer
                        ? "✦ Người lạ đã gửi — chờ bạn"
                        : r.my_answer
                        ? "Đang chờ người lạ gửi"
                        : "Đang mở"}
                    </span>
                  </div>

                  <p className="font-editorial text-lg leading-snug text-[var(--text-primary)]">
                    “{r.question}”
                  </p>

                  {r.unlocked ? (
                    <div className="grid gap-3.5 sm:grid-cols-2">
                      <div className="rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)]/70 p-4">
                        <p className="text-xs font-medium text-[var(--accent-amber)]">Bạn</p>
                        <p className="ah-reading-prose mt-2 !text-sm">{r.my_answer}</p>
                      </div>
                      <div className="rounded-2xl border border-[var(--accent-sage)]/35 bg-[var(--bg-night)]/65 p-4">
                        <p className="text-xs font-medium text-[var(--accent-sage)]">Người lạ bên kia</p>
                        <p className="ah-reading-prose mt-2 !text-sm">{r.partner_answer}</p>
                      </div>
                    </div>
                  ) : r.my_answer ? (
                    <div className="grid gap-3.5 sm:grid-cols-2">
                      <div className="rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)]/70 p-4">
                        <p className="text-xs font-medium text-[var(--accent-amber)]">Bạn đã gửi</p>
                        <p className="ah-reading-prose mt-2 !text-sm">{r.my_answer}</p>
                      </div>
                      <div className="flex items-center justify-center rounded-2xl border border-dashed border-[var(--border-subtle)] bg-[var(--bg-night)]/40 p-5 text-center text-xs leading-relaxed text-[var(--text-muted)]">
                        {session.status === "waiting_match"
                          ? "Đang chờ một người lạ cùng tâm trạng bước qua Cánh cửa I. Trang sẽ tự cập nhật khi hai bạn ghép nối."
                          : "Đang chờ người lạ gửi câu trả lời — ngay khi họ bấm gửi, cả hai câu trả lời sẽ cùng mở ra."}
                      </div>
                    </div>
                  ) : isCurrentOpen ? (
                    <form
                      onSubmit={(e) => void handleSubmitRound(e, r.round_no as 2 | 3)}
                      className="space-y-3.5 pt-1"
                    >
                      {r.partner_submitted && (
                        <p className="rounded-xl border border-[var(--accent-amber)]/45 bg-[var(--accent-amber)]/12 px-4 py-2.5 text-xs text-[var(--accent-amber)]">
                          ✦ Người lạ bên kia đã gửi câu trả lời rồi! Viết câu trả lời của bạn để cùng mở khóa ngay bây
                          giờ.
                        </p>
                      )}
                      <textarea
                        rows={5}
                        maxLength={MAX_DOOR_CHARS}
                        value={draft}
                        onChange={(e) => setDraft(e.target.value)}
                        placeholder={r.hint}
                        className="ah-input font-editorial min-h-[135px] resize-y !p-4 !text-[1.02rem] !leading-[1.8]"
                      />
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                        <span>Không để lại SĐT, email hay tài khoản mạng xã hội.</span>
                        <span>
                          {draft.length} / {MAX_DOOR_CHARS}
                        </span>
                      </div>
                      <div className="flex justify-end">
                        <button
                          type="submit"
                          disabled={submitting || !draft.trim()}
                          className="ah-btn-primary"
                        >
                          {submitting
                            ? "Đang gửi..."
                            : r.partner_submitted
                            ? `Gửi & Mở khóa Cánh cửa ${r.round_no}`
                            : `Gửi câu trả lời Cánh cửa ${r.round_no}`}
                        </button>
                      </div>
                    </form>
                  ) : null}
                </article>
              );
            })}
          </div>

          {/* Mutual continuation card after all 3 doors unlock */}
          {session.status === "converted" && session.converted_thread_id && (
            <div className="ah-card flex flex-wrap items-center justify-between gap-4 border-[var(--accent-amber)]/50 p-6">
              <div>
                <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                  ✦ Cả hai đã đồng ý viết tiếp
                </p>
                <p className="mt-1 text-sm text-[var(--text-secondary)]">
                  Hành trình 3 Cánh Cửa đã nối sang một chuỗi thư chậm riêng trong Hộp thư của hai bạn.
                </p>
              </div>
              <Link href={`/threads/${session.converted_thread_id}`} className="ah-btn-primary">
                Mở chuỗi thư ngay →
              </Link>
            </div>
          )}

          {session.can_continue_to_letters && (
            <div className="ah-card space-y-4 border-[var(--accent-amber)]/45 p-6">
              <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">
                ✦ Cả 3 cánh cửa đều đã mở
              </p>
              <h2 className="font-editorial text-xl font-normal">
                Bạn có muốn tiếp tục trò chuyện qua Hòm thư chậm cùng người lạ này không?
              </h2>
              {session.partner_want_continue && !session.my_want_continue && (
                <p className="text-sm text-[var(--accent-amber)]">
                  Người lạ bên kia đã bấm muốn giữ liên lạc qua hòm thư. Nếu bạn cũng đồng ý, chuỗi thư sẽ mở ngay!
                </p>
              )}
              {session.my_want_continue ? (
                <p className="text-sm text-[var(--text-secondary)]">
                  Bạn đã chọn muốn viết tiếp. Chuỗi thư sẽ tự động mở ngay khi người lạ kia cũng bấm đồng ý.
                </p>
              ) : (
                <div className="flex flex-wrap gap-3">
                  <button
                    type="button"
                    disabled={continuing}
                    onClick={() => void handleContinueToLetters()}
                    className="ah-btn-primary"
                  >
                    {continuing ? "Đang kết nối..." : "Có, chuyển sang Hòm thư chậm"}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmAction("close")}
                    className="ah-btn-secondary"
                  >
                    Chúc ngủ ngon và khép lại
                  </button>
                </div>
              )}
            </div>
          )}

          {isClosed && (
            <div className="ah-card p-5 text-center text-sm text-[var(--text-secondary)]">
              Hành trình 3 Cánh Cửa này đã khép lại.{" "}
              <Link href="/doors" className="text-[var(--accent-amber)] underline">
                Mở một cánh cửa mới
              </Link>
            </div>
          )}
        </section>
      ) : null}
    </AppShell>
  );
}

