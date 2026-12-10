"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  api,
  ApiError,
  isOwnerPost,
  type ImpressionFeedbackValue,
  type PostDetail,
  type ResonanceKind,
} from "@/lib/api";
import { useAuth, useReadingContext } from "@/lib/context";
import {
  displayAuthorName,
  formatLocalDateTime,
  POST_STATUS_LABELS,
  POST_TYPE_LABELS,
  RESONANCE_KIND_LABELS,
  RESONANCE_MOODS,
} from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { ReportModal } from "@/components/ReportModal";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice, LoadingView, NotFoundView } from "@/components/SystemStates";

export default function PostDetailPage() {
  const params = useParams<{ id: string }>();
  const postId = params.id;
  const router = useRouter();
  const { markRestricted } = useAuth();
  const { getImpression } = useReadingContext();

  const [post, setPost] = useState<PostDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  // Owner delete confirmation
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  // Reader actions (3 Resonance Moods)
  const [myMood, setMyMood] = useState<ResonanceKind | null>(null);
  const [resonating, setResonating] = useState(false);
  const [feedbackSent, setFeedbackSent] = useState<ImpressionFeedbackValue | null>(null);
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [confirmBlock, setConfirmBlock] = useState(false);
  const [blocking, setBlocking] = useState(false);
  const [actionError, setActionError] = useState<ApiError | null>(null);

  const impressionMeta = postId ? getImpression(postId) : null;

  const loadPost = useCallback(async () => {
    if (!postId) return;
    setLoading(true);
    setNotFound(false);
    setError(null);
    try {
      const data = await api.getPost(postId);
      setPost(data);
      if (!isOwnerPost(data)) {
        setMyMood(data.my_resonance_kind ?? (data.resonated_by_me ? "me_too" : null));
      }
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
  }, [postId, markRestricted]);

  useEffect(() => {
    void loadPost();
  }, [loadPost]);

  const handleDelete = async () => {
    if (!postId) return;
    setDeleting(true);
    setActionError(null);
    try {
      await api.deletePost(postId);
      router.replace("/posts");
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "POST_ALREADY_REMOVED") {
          router.replace("/posts");
          return;
        }
        setActionError(err);
      } else {
        setActionError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setDeleting(false);
    }
  };

  const handleSelectMood = async (kind: ResonanceKind) => {
    if (!postId || resonating) return;
    setResonating(true);
    setActionError(null);
    try {
      if (myMood === kind) {
        await api.removeResonance(postId);
        setMyMood(null);
      } else {
        if (myMood !== null) {
          await api.removeResonance(postId);
        }
        await api.addResonance(postId, impressionMeta?.fromPostId ?? null, kind);
        setMyMood(kind);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "ALREADY_RESONATED") {
          setMyMood(kind);
        } else if (err.code === "EMAIL_NOT_VERIFIED") {
          router.replace("/verify-pending");
          return;
        } else {
          setActionError(err);
        }
      } else {
        setActionError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setResonating(false);
    }
  };

  const handleFeedback = async (value: ImpressionFeedbackValue) => {
    if (!impressionMeta || feedbackBusy) return;
    setFeedbackBusy(true);
    setActionError(null);
    try {
      await api.sendImpressionFeedback(impressionMeta.impressionId, value);
      setFeedbackSent(value);
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setFeedbackBusy(false);
    }
  };

  const handleBlockAuthor = async () => {
    if (!postId || blocking) return;
    setBlocking(true);
    setActionError(null);
    try {
      await api.blockPostAuthor(postId);
      router.replace("/posts");
    } catch (err) {
      setActionError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setBlocking(false);
    }
  };

  return (
    <AppShell>
      {loading ? (
        <LoadingView label="Đang mở bài viết..." />
      ) : notFound ? (
        <NotFoundView message="Không tìm thấy bài này." backHref="/posts" backLabel="Về Bài của tôi" />
      ) : error ? (
        <ErrorNotice error={error} onRetry={() => void loadPost()} />
      ) : post && isOwnerPost(post) ? (
        /* 3.6 Chi tiết bài của tôi */
        <article className="space-y-6">
          <div className="flex items-center justify-between">
            <Link href="/posts" className="ah-btn-ghost !px-0">
              ← Bài của tôi
            </Link>
            {POST_STATUS_LABELS[post.status] && (
              <span className="rounded-full bg-[var(--bg-elevated)] px-3 py-1 text-xs text-[var(--text-secondary)]">
                {POST_STATUS_LABELS[post.status]}
              </span>
            )}
          </div>

          {(post.status === "crisis" || post.support) && (
            <SupportBox
              payload={post.support}
              variant="prominent"
              heading="Bạn không phải đi qua lúc này một mình"
            />
          )}

          <div className="ah-card space-y-5 p-6 sm:p-8">
            <header className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b border-[var(--border-subtle)] pb-4 text-xs text-[var(--text-muted)]">
              {post.unsent_recipient_label && (
                <span className="rounded-full bg-[var(--accent-amber)]/16 px-2.5 py-0.5 font-medium text-[var(--accent-amber)]">
                  ✦ Thư thất lạc · {post.unsent_recipient_label}
                </span>
              )}
              <span>{POST_TYPE_LABELS[post.type] || post.type}</span>
              {post.topic && (
                <>
                  <span aria-hidden="true">•</span>
                  <span>{post.topic.name}</span>
                </>
              )}
              <span aria-hidden="true">•</span>
              <span>{formatLocalDateTime(post.created_at)}</span>
              <span aria-hidden="true">•</span>
              <span>{post.is_anonymous ? "Ẩn danh («Một người lạ»)" : "Hiện tên gọi của bạn"}</span>
            </header>

            {post.prompt_question && (
              <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-4 py-2.5 text-xs italic text-[var(--accent-amber)]">
                ✦ Câu hỏi đêm: “{post.prompt_question}”
              </p>
            )}

            <div className="ah-reading-prose">{post.content}</div>

            {post.resonance_moods_received && post.resonance_moods_received.length > 0 && (
              <div className="border-t border-[var(--border-subtle)] pt-4 text-xs text-[var(--accent-sage)]">
                Có người đã dừng lại bên bài viết này và gửi lại:{" "}
                {post.resonance_moods_received
                  .map((m) => `«${RESONANCE_KIND_LABELS[m] || m}»`)
                  .join(", ")}
                .
              </div>
            )}
          </div>

          <ErrorNotice error={actionError} />

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3">
              {post.status === "published" && (
                <Link href={`/posts/${post.id}/similar`} className="ah-btn-primary">
                  Xem truyện song song
                </Link>
              )}
            </div>

            {post.status !== "removed" && !confirmDelete && (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                className="ah-btn-ghost text-[var(--accent-rose)]"
              >
                Xóa bài
              </button>
            )}
          </div>

          {confirmDelete && (
            <div className="rounded-2xl border border-[rgba(223,144,144,0.34)] bg-[rgba(223,144,144,0.08)] p-5">
              <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                Bài sẽ biến mất khỏi hệ thống. Các cuộc trao đổi thư đang mở vẫn giữ nguyên.
              </p>
              <div className="mt-4 flex flex-wrap gap-2.5">
                <button
                  type="button"
                  disabled={deleting}
                  onClick={() => void handleDelete()}
                  className="ah-btn-danger"
                >
                  {deleting ? "Đang xóa..." : "Xác nhận xóa bài"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDelete(false)}
                  className="ah-btn-secondary"
                >
                  Giữ lại
                </button>
              </div>
            </div>
          )}
        </article>
      ) : post ? (
        /* 3.8 Đọc một bài của người khác */
        <article className="space-y-6">
          <div className="flex items-center justify-between">
            <button type="button" onClick={() => router.back()} className="ah-btn-ghost !px-0">
              ← Quay lại
            </button>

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
                  className="ah-card absolute right-0 z-20 mt-1.5 w-64 space-y-1 p-2 shadow-xl"
                >
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setReportOpen(true);
                    }}
                    className="w-full rounded-xl px-3 py-2.5 text-left text-sm text-[var(--text-primary)] hover:bg-[var(--bg-elevated)]"
                  >
                    Báo cáo bài viết
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      setMenuOpen(false);
                      setConfirmBlock(true);
                    }}
                    className="w-full rounded-xl px-3 py-2.5 text-left text-sm text-[var(--accent-rose)] hover:bg-[var(--bg-elevated)]"
                  >
                    Không muốn thấy người này nữa
                  </button>
                </div>
              )}
            </div>
          </div>

          <div className="ah-card space-y-5 p-6 sm:p-8">
            <header className="flex flex-wrap items-center gap-x-2.5 gap-y-1 border-b border-[var(--border-subtle)] pb-4 text-xs text-[var(--text-muted)]">
              {post.unsent_recipient_label && (
                <span className="rounded-full bg-[var(--accent-amber)]/16 px-2.5 py-0.5 font-medium text-[var(--accent-amber)]">
                  ✦ Thư thất lạc · {post.unsent_recipient_label}
                </span>
              )}
              <span className="font-medium text-[var(--text-secondary)]">
                {displayAuthorName(post.author)}
              </span>
              <span aria-hidden="true">•</span>
              <span>{POST_TYPE_LABELS[post.type] || post.type}</span>
              {post.topic && (
                <>
                  <span aria-hidden="true">•</span>
                  <span>{post.topic.name}</span>
                </>
              )}
              <span aria-hidden="true">•</span>
              <span>{formatLocalDateTime(post.published_at)}</span>
            </header>

            {post.prompt_question && (
              <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/60 px-4 py-2.5 text-xs italic text-[var(--accent-amber)]">
                ✦ Câu hỏi đêm: “{post.prompt_question}”
              </p>
            )}

            <div className="ah-reading-prose">{post.content}</div>
          </div>

          <ErrorNotice error={actionError} />

          {/* 3 Sắc thái đồng cảm + Nút Viết thư hồi đáp */}
          <div className="ah-card space-y-3.5 p-5">
            <p className="text-xs text-[var(--text-muted)]">
              Gửi lại một tín hiệu đồng cảm âm thầm (không hiển thị số đếm công khai):
            </p>
            <div className="flex flex-wrap items-center gap-2.5">
              {RESONANCE_MOODS.map((m) => {
                const active = myMood === m.kind;
                return (
                  <button
                    key={m.kind}
                    type="button"
                    disabled={resonating}
                    aria-pressed={active}
                    onClick={() => void handleSelectMood(m.kind)}
                    className={active ? "ah-btn-primary !text-xs" : "ah-btn-secondary !text-xs"}
                  >
                    <span aria-hidden="true">{m.symbol}</span>
                    <span>{m.label}</span>
                  </button>
                );
              })}
            </div>

            <div className="border-t border-[var(--border-subtle)] pt-3.5">
              <Link href={`/posts/${post.id}/reply`} className="ah-btn-secondary">
                {post.allow_proxy_reply && post.unsent_recipient_label
                  ? "Viết lời hồi âm thay người không thể gửi"
                  : "Viết thư hồi đáp cho tác giả"}
              </Link>
            </div>
          </div>

          {impressionMeta && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3 text-xs text-[var(--text-secondary)]">
              <span>Câu chuyện này có gần với điều bạn vừa viết không?</span>
              {feedbackSent ? (
                <span className="text-[var(--accent-sage)]">
                  Cảm ơn bạn đã góp ý ({feedbackSent === "relevant" ? "Hợp" : "Chưa hợp"}).
                </span>
              ) : (
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={feedbackBusy}
                    onClick={() => void handleFeedback("relevant")}
                    className="ah-btn-secondary !min-h-8 !px-3.5 !py-1 !text-xs"
                  >
                    Hợp
                  </button>
                  <button
                    type="button"
                    disabled={feedbackBusy}
                    onClick={() => void handleFeedback("not_relevant")}
                    className="ah-btn-ghost !min-h-8 !px-3.5 !py-1 !text-xs"
                  >
                    Chưa hợp
                  </button>
                </div>
              )}
            </div>
          )}

          {confirmBlock && (
            <div className="rounded-2xl border border-[rgba(223,144,144,0.34)] bg-[rgba(223,144,144,0.08)] p-5">
              <p className="text-sm leading-relaxed text-[var(--text-primary)]">
                Bạn và người này sẽ không còn thấy bài hay thư của nhau.
              </p>
              <div className="mt-4 flex flex-wrap gap-2.5">
                <button
                  type="button"
                  disabled={blocking}
                  onClick={() => void handleBlockAuthor()}
                  className="ah-btn-danger"
                >
                  {blocking ? "Đang xử lý..." : "Xác nhận"}
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmBlock(false)}
                  className="ah-btn-secondary"
                >
                  Hủy
                </button>
              </div>
            </div>
          )}

          <ReportModal
            open={reportOpen}
            targetType="post"
            targetId={post.id}
            onClose={() => setReportOpen(false)}
          />
        </article>
      ) : null}
    </AppShell>
  );
}
