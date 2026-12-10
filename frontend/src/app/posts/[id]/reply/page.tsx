"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { api, ApiError, type ThreadCreatedResponse } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { useIdempotencyKey } from "@/lib/hooks";
import { AppShell } from "@/components/AppShell";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice } from "@/components/SystemStates";

const MAX_LETTER_CHARS = 5_000;

export default function ReplyPostPage() {
  const params = useParams<{ id: string }>();
  const postId = params.id;
  const router = useRouter();
  const { markRestricted } = useAuth();

  // Strictly in-memory draft — NEVER stored in localStorage, IndexedDB, or URL.
  const [content, setContent] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiError | string | null>(null);
  const [created, setCreated] = useState<ThreadCreatedResponse | null>(null);

  const { key: idempotencyKey, rotate } = useIdempotencyKey(`${postId}|${content}`);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!postId) return;
    const trimmed = content.trim();
    if (!trimmed) {
      setError("Hãy viết vài dòng thư trước khi gửi nhé.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const res = await api.createThread(postId, trimmed, idempotencyKey);
      setContent("");
      setCreated(res);
      rotate();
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

  const isThreadExists = error instanceof ApiError && error.code === "THREAD_EXISTS";

  return (
    <AppShell requireVerified>
      {created ? (
        <section className="ah-card space-y-5 p-6 sm:p-8">
          <p className="text-xs uppercase tracking-[0.16em] text-[var(--accent-amber)]">Hồi đáp</p>

          {created.message.status === "rejected" ? (
            <>
              <h1 className="font-editorial text-2xl font-normal">Thư này chưa thể gửi đi.</h1>
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                Cảm ơn bạn đã dừng lại để lắng nghe. Lá thư này hiện chưa thể chuyển tới người nhận.
              </p>
            </>
          ) : (
            <>
              <h1 className="font-editorial text-2xl font-normal">
                Thư đã được gửi đi và sẽ đến nơi sau khi được xem xét.
              </h1>
              <p className="text-sm leading-relaxed text-[var(--text-secondary)]">
                Sau khi được duyệt, thư sẽ đến người nhận sau một khoảng thời gian chậm rãi. Bạn có thể theo dõi trạng
                thái trong Hộp thư.
              </p>
            </>
          )}

          {created.message.support && <SupportBox payload={created.message.support} variant="prominent" />}

          <div className="flex flex-wrap items-center gap-3 pt-2">
            <Link href="/inbox" className="ah-btn-primary">
              Về Hộp thư
            </Link>
            <Link href={`/threads/${created.thread.id}`} className="ah-btn-secondary">
              Xem chuỗi thư
            </Link>
          </div>
        </section>
      ) : (
        <section className="space-y-6">
          <div>
            <Link href={`/posts/${postId}`} className="ah-btn-ghost !px-0">
              ← Quay lại bài viết
            </Link>
          </div>

          <header className="space-y-2">
            <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Viết thư hồi đáp</h1>
            <div className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-sm leading-relaxed text-[var(--text-secondary)]">
              <ul className="space-y-1.5">
                <li>
                  • Lá thư làm quen đầu tiên sẽ đến sau khoảng 1–2 giờ để giữ nhịp chậm rãi (có thể lâu hơn trong bản
                  thử nghiệm kín vì thư được xem xét thủ công trước).
                </li>
                <li>
                  • Sau khi tác giả bấm <strong>Nhận trả lời</strong>, nhịp thư tiếp theo sẽ nhanh hơn (khoảng 5–15 phút).
                </li>
                <li>
                  • Mỗi chặng có 6 lá thư, và có thể mở thêm <strong>+6 lá thư</strong> khi cả hai cùng đồng ý viết tiếp.
                </li>
              </ul>
            </div>
          </header>

          <SupportBox variant="compact" />

          <form onSubmit={handleSubmit} className="ah-card space-y-5 p-5 sm:p-7">
            <div className="space-y-2">
              <label htmlFor="reply-content" className="block text-sm text-[var(--text-secondary)]">
                Lá thư đầu tiên của bạn
              </label>
              <textarea
                id="reply-content"
                rows={9}
                maxLength={MAX_LETTER_CHARS}
                value={content}
                onChange={(e) => setContent(e.target.value)}
                placeholder="Viết điều gì đó chân thành và nhẹ nhàng gửi tới tác giả..."
                className="ah-input font-editorial min-h-[220px] resize-y !p-4 !text-[1.05rem] !leading-[1.85]"
              />
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                <span>Xin đừng để lại số điện thoại, tài khoản mạng xã hội hay thông tin liên lạc cá nhân.</span>
                <span>
                  {content.length.toLocaleString("vi-VN")} / {MAX_LETTER_CHARS.toLocaleString("vi-VN")}
                </span>
              </div>
            </div>

            <ErrorNotice error={error} context="thread" />

            {isThreadExists && (
              <div>
                <Link href="/inbox" className="ah-btn-secondary">
                  Mở Hộp thư để xem chuỗi thư hiện có
                </Link>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-end gap-3">
              <Link href={`/posts/${postId}`} className="ah-btn-secondary">
                Hủy
              </Link>
              <button
                type="submit"
                disabled={submitting || !content.trim()}
                className="ah-btn-primary"
              >
                {submitting ? "Đang gửi thư..." : "Gửi thư hồi đáp"}
              </button>
            </div>
          </form>
        </section>
      )}
    </AppShell>
  );
}

