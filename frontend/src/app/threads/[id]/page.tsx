"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { api, ApiError, type SupportResourcesResponse, type ThreadDetailResponse } from "@/lib/api";
import { useAuth } from "@/lib/context";
import {
  displayAuthorName,
  formatLocalDateTime,
  makeExcerpt,
  MESSAGE_STATUS_LABELS,
  THREAD_KIND_LABELS,
} from "@/lib/copy";
import { useIdempotencyKey } from "@/lib/hooks";
import { AppShell } from "@/components/AppShell";
import { ReportModal } from "@/components/ReportModal";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice, LoadingView, NotFoundView } from "@/components/SystemStates";

const MAX_LETTER_CHARS = 5_000;

export default function ThreadDetailPage() {
  const params = useParams<{ id: string }>();
  const threadId = params.id;
  const router = useRouter();
  const { markRestricted } = useAuth();

  const [thread, setThread] = useState<ThreadDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  // Strictly in-memory reply draft — NEVER saved to browser storage or URL.
  const [replyText, setReplyText] = useState("");
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<ApiError | string | null>(null);
  const [sentSupport, setSentSupport] = useState<SupportResourcesResponse | null>(null);

  // Thread actions
  const [actionBusy, setActionBusy] = useState(false);
  const [extending, setExtending] = useState(false);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [confirmAction, setConfirmAction] = useState<"decline" | "close" | "block" | null>(null);
  const [reportMsgId, setReportMsgId] = useState<string | null>(null);

  const markedReadRef = useRef<Set<string>>(new Set());

  const { key: idempotencyKey, rotate } = useIdempotencyKey(`${threadId}|${replyText}`);

  const loadThread = useCallback(async () => {
    if (!threadId) return;
    setError(null);
    setNotFound(false);
    try {
      const data = await api.getThread(threadId);
      setThread(data);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 404 || err.code === "NOT_FOUND") {
          setNotFound(true);
        } else if (err.code === "ACCOUNT_RESTRICTED") {
          markRestricted();
        } else {
          setError(err);
        }
      } else {
        setError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setLoading(false);
    }
  }, [threadId, markRestricted]);

  useEffect(() => {
    setLoading(true);
    void loadThread();
  }, [loadThread]);

  // Mark counterparty delivered letter as read only once it actually renders on screen.
  useEffect(() => {
    if (!thread || !threadId) return;
    for (const msg of thread.messages) {
      if (!msg.is_mine && msg.status === "delivered" && !msg.read_at && !markedReadRef.current.has(msg.id)) {
        markedReadRef.current.add(msg.id);
        void api.markMessageRead(threadId, msg.id).catch(() => {
          markedReadRef.current.delete(msg.id);
        });
      }
    }
  }, [thread, threadId]);

  const handleAccept = async () => {
    if (!threadId) return;
    setActionBusy(true);
    setActionError(null);
    try {
      await api.acceptThread(threadId);
      await loadThread();
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setActionBusy(false);
    }
  };

  const handleRequestExtend = async () => {
    if (!threadId || extending) return;
    setExtending(true);
    setActionError(null);
    try {
      await api.extendThread(threadId);
      await loadThread();
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setExtending(false);
    }
  };

  const handleConfirmAction = async () => {
    if (!threadId || !confirmAction) return;
    setActionBusy(true);
    setActionError(null);
    try {
      if (confirmAction === "decline") {
        await api.declineThread(threadId);
      } else if (confirmAction === "close") {
        await api.closeThread(threadId);
      } else if (confirmAction === "block") {
        await api.blockThread(threadId);
      }
      setConfirmAction(null);
      await loadThread();
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setActionBusy(false);
    }
  };

  const handleSendReply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!threadId) return;
    const trimmed = replyText.trim();
    if (!trimmed) {
      setSendError("Hãy viết vài dòng trước khi gửi nhé.");
      return;
    }

    setSending(true);
    setSendError(null);
    try {
      const sent = await api.sendMessage(threadId, trimmed, idempotencyKey);
      setReplyText("");
      rotate();
      if (sent.support) {
        setSentSupport(sent.support);
      }
      await loadThread();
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
        setSendError(err);
      } else {
        setSendError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setSending(false);
    }
  };

  const isEnded =
    thread !== null &&
    (thread.status === "closed" || thread.status === "declined" || thread.status === "blocked");

  const hasMyInFlight =
    thread?.messages.some(
      (m) => m.is_mine && (m.status === "pending" || m.status === "scheduled" || m.status === "in_review")
    ) ?? false;

  const limitReached =
    thread !== null &&
    thread.messages.reduce((maxSeq, m) => Math.max(maxSeq, m.seq), 0) >= thread.max_letters;

  const currentLetterNumber = thread
    ? Math.max(
        thread.messages.length,
        thread.messages.reduce((maxSeq, m) => Math.max(maxSeq, m.seq), 0)
      )
    : 0;

  return (
    <AppShell>
      {loading ? (
        <LoadingView label="Đang mở chuỗi thư..." />
      ) : notFound ? (
        <NotFoundView message="Không tìm thấy chuỗi thư này." backHref="/inbox" backLabel="Về Hộp thư" />
      ) : error ? (
        <ErrorNotice error={error} onRetry={() => void loadThread()} />
      ) : thread ? (
        <section className="space-y-6">
          <div className="flex items-center justify-between gap-3">
            <Link href="/inbox" className="ah-btn-ghost !px-0">
              ← Hộp thư
            </Link>

            {!isEnded && (
              <div className="relative">
                <button
                  type="button"
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                  onClick={() => setMenuOpen((prev) => !prev)}
                  className="ah-btn-ghost"
                >
                  Tùy chọn •••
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
                      Kết thúc cuộc trao đổi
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
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Original post excerpt & thread progress */}
          <header className="ah-card space-y-3 p-5">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
              <div className="flex flex-wrap items-center gap-2">
                <span>
                  Trao đổi cùng <strong className="font-medium text-[var(--text-secondary)]">{thread.counterparty_label}</strong>
                </span>
                {thread.thread_kind && THREAD_KIND_LABELS[thread.thread_kind] && (
                  <span className="rounded-full bg-[var(--accent-amber)]/16 px-2.5 py-0.5 text-[0.7rem] text-[var(--accent-amber)]">
                    ✦ {THREAD_KIND_LABELS[thread.thread_kind]}
                    {thread.post.unsent_recipient_label ? ` · ${thread.post.unsent_recipient_label}` : ""}
                  </span>
                )}
              </div>
              <span>
                Lá thư thứ {currentLetterNumber} trên tối đa {thread.max_letters}
              </span>
            </div>
            <p className="font-editorial text-sm leading-relaxed text-[var(--text-secondary)]">
              “{makeExcerpt(thread.post.content, 200)}”
            </p>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
              <span>Bài gốc của {displayAuthorName(thread.post.author)}</span>
              <Link
                href={`/posts/${thread.post.id}`}
                className="text-[var(--accent-amber)] hover:underline"
              >
                Đọc bài gốc
              </Link>
            </div>
          </header>

          {confirmAction && (
            <div className="rounded-2xl border border-[rgba(223,144,144,0.34)] bg-[rgba(223,144,144,0.08)] p-5">
              <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                {confirmAction === "decline"
                  ? "Bạn chắc chắn chưa muốn tiếp tục cuộc trao đổi này lúc này? Người viết thư sẽ chỉ thấy cuộc trao đổi đã kết thúc."
                  : confirmAction === "close"
                  ? "Cuộc trao đổi sẽ khép lại và cả hai sẽ không thể gửi thêm thư trong chuỗi này."
                  : "Thư chưa giao sẽ bị hủy và hai bạn sẽ không còn thấy bài hay thư của nhau."}
              </p>
              <div className="mt-4 flex flex-wrap gap-2.5">
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => void handleConfirmAction()}
                  className={confirmAction === "block" ? "ah-btn-danger" : "ah-btn-primary"}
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

          <ErrorNotice error={actionError} />

          {/* Letters list ordered by seq — NEVER shows "đã đọc" to sender! */}
          <div className="space-y-4">
            {thread.messages.map((msg) => {
              const friendlyStatus = MESSAGE_STATUS_LABELS[msg.status] || msg.status;
              const ts = msg.delivered_at || msg.created_at;
              return (
                <article
                  key={msg.id}
                  className={`rounded-2xl border p-5 sm:p-6 ${
                    msg.is_mine
                      ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]/70"
                      : "border-[var(--border-subtle)] bg-[var(--bg-surface)]"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-[var(--text-primary)]">
                        {msg.sender_label}
                        {msg.is_mine ? " (Bạn)" : ""}
                      </span>
                      <span aria-hidden="true">•</span>
                      <span>Lá thư #{msg.seq}</span>
                    </div>
                    <span>{formatLocalDateTime(ts)}</span>
                  </div>

                  <div className="ah-reading-prose mt-4">{msg.content}</div>

                  {msg.is_mine && (
                    <p className="mt-4 border-t border-[var(--border-subtle)] pt-3 text-xs text-[var(--text-secondary)]">
                      Trạng thái: {friendlyStatus}
                    </p>
                  )}

                  {msg.is_mine && msg.support && (
                    <div className="mt-4">
                      <SupportBox payload={msg.support} variant="prominent" />
                    </div>
                  )}

                  {!msg.is_mine && msg.status === "delivered" && (
                    <div className="mt-4 flex justify-end border-t border-[var(--border-subtle)] pt-3">
                      <button
                        type="button"
                        onClick={() => setReportMsgId(msg.id)}
                        className="ah-btn-ghost !min-h-8 !px-2.5 !text-xs"
                      >
                        Báo cáo thư
                      </button>
                    </div>
                  )}
                </article>
              );
            })}
          </div>

          {sentSupport && <SupportBox payload={sentSupport} variant="prominent" />}

          {/* Mutual +6 extension card when approaching/reaching the current 6-letter milestone */}
          {thread.can_request_extend && (
            <div className="rounded-2xl border border-[var(--accent-amber)]/45 bg-[var(--accent-amber)]/10 p-5">
              {thread.extend_requested_by_counterparty && !thread.extend_requested_by_me ? (
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                    ✦ {thread.counterparty_label} muốn mở thêm một chặng nữa (+6 lá thư). Bạn có muốn viết tiếp cùng họ
                    không?
                  </p>
                  <button
                    type="button"
                    disabled={extending}
                    onClick={() => void handleRequestExtend()}
                    className="ah-btn-primary !min-h-9 !px-4 !text-xs"
                  >
                    {extending ? "Đang mở thêm..." : "Đồng ý viết thêm (+6 lá)"}
                  </button>
                </div>
              ) : thread.extend_requested_by_me ? (
                <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                  ✦ Bạn đã ngỏ lời viết thêm một chặng nữa (+6 lá thư). Chuỗi thư sẽ tự động mở tiếp ngay khi{" "}
                  {thread.counterparty_label.toLowerCase()} cũng đồng ý.
                </p>
              ) : (
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
                    Hai bạn đang ở cuối chặng {thread.max_letters} lá thư hiện tại. Nếu cả hai cùng đồng ý, chuỗi thư sẽ
                    mở thêm +6 lá nữa.
                  </p>
                  <button
                    type="button"
                    disabled={extending}
                    onClick={() => void handleRequestExtend()}
                    className="ah-btn-secondary !min-h-9 !px-4 !text-xs"
                  >
                    {extending ? "Đang gửi..." : "Viết thêm một chặng (+6 lá)"}
                  </button>
                </div>
              )}
            </div>
          )}

          {/* Bottom state / composer */}
          {isEnded ? (
            <div className="ah-card p-5 text-center text-sm text-[var(--text-secondary)]">
              Cuộc trao đổi này đã kết thúc.
            </div>
          ) : thread.status === "pending" && thread.role === "initiator" ? (
            <div className="ah-card p-5 text-center text-sm text-[var(--text-secondary)]">
              Đang chờ tác giả phản hồi.
            </div>
          ) : thread.status === "pending" && thread.role === "author" ? (
            <div className="ah-card space-y-4 p-6">
              <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                Bạn có muốn tiếp tục trao đổi thư với {thread.counterparty_label} không?
              </p>
              <div className="flex flex-wrap gap-3">
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => void handleAccept()}
                  className="ah-btn-primary"
                >
                  {actionBusy ? "Đang xác nhận..." : "Nhận trả lời"}
                </button>
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() => setConfirmAction("decline")}
                  className="ah-btn-secondary"
                >
                  Chưa thể lúc này
                </button>
              </div>
            </div>
          ) : limitReached ? (
            <div className="ah-card p-5 text-center text-sm text-[var(--text-secondary)]">
              Cuộc trao đổi đã đủ số lá thư.
            </div>
          ) : hasMyInFlight ? (
            <div className="ah-card p-5 text-center text-sm text-[var(--text-secondary)]">
              Thư của bạn đang trên đường. Bạn có thể viết tiếp khi thư đã đến nơi.
            </div>
          ) : (
            <form onSubmit={handleSendReply} className="ah-card space-y-4 p-5 sm:p-6">
              <SupportBox variant="compact" />

              <div className="space-y-2">
                <label htmlFor="thread-reply" className="block text-sm font-medium">
                  Viết lá thư tiếp theo
                </label>
                <textarea
                  id="thread-reply"
                  rows={7}
                  maxLength={MAX_LETTER_CHARS}
                  value={replyText}
                  onChange={(e) => setReplyText(e.target.value)}
                  placeholder="Viết hồi đáp của bạn..."
                  className="ah-input font-editorial min-h-[180px] resize-y !p-4 !text-[1.03rem] !leading-[1.85]"
                />
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                  <span>Nhịp đêm đã kết nối: thư sẽ đến sau khoảng 5–15 phút (khi được xem xét xong).</span>
                  <span>
                    {replyText.length.toLocaleString("vi-VN")} / {MAX_LETTER_CHARS.toLocaleString("vi-VN")}
                  </span>
                </div>
              </div>

              <ErrorNotice error={sendError} context="message" />

              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={sending || !replyText.trim()}
                  className="ah-btn-primary"
                >
                  {sending ? "Đang gửi..." : "Gửi thư"}
                </button>
              </div>
            </form>
          )}

          {reportMsgId && (
            <ReportModal
              open={true}
              targetType="message"
              targetId={reportMsgId}
              onClose={() => setReportMsgId(null)}
            />
          )}
        </section>
      ) : null}
    </AppShell>
  );
}

