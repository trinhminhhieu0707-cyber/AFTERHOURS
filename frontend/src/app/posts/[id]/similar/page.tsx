"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { api, ApiError, type SimilarStoriesResponse, type SimilarStoryItem } from "@/lib/api";
import { useReadingContext } from "@/lib/context";
import { displayAuthorName, makeExcerpt } from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { ErrorNotice, LoadingView, NotFoundView } from "@/components/SystemStates";

const MAX_PENDING_POLLS = 5;
const PENDING_POLL_DELAY_MS = 2500;

export default function SimilarStoriesPage() {
  const params = useParams<{ id: string }>();
  const postId = params.id;
  const router = useRouter();
  const { rememberImpression } = useReadingContext();

  const [data, setData] = useState<SimilarStoriesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [pollCount, setPollCount] = useState(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const fetchSimilar = useCallback(async () => {
    if (!postId) return;
    setError(null);
    setNotFound(false);
    try {
      const res = await api.getSimilarPosts(postId);
      setData(res);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 404 || err.code === "NOT_FOUND") {
          setNotFound(true);
        } else {
          setError(err);
        }
      } else {
        setError(new ApiError({ status: 0, code: "NETWORK_ERROR" }));
      }
    } finally {
      setLoading(false);
    }
  }, [postId]);

  useEffect(() => {
    setLoading(true);
    setPollCount(0);
    void fetchSimilar();
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [fetchSimilar]);

  useEffect(() => {
    if (data?.status !== "pending_embedding") return;
    if (pollCount >= MAX_PENDING_POLLS) return;

    timerRef.current = setTimeout(() => {
      setPollCount((c) => c + 1);
      void fetchSimilar();
    }, PENDING_POLL_DELAY_MS);

    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [data?.status, pollCount, fetchSimilar]);

  const handleOpenStory = (item: SimilarStoryItem) => {
    if (postId) {
      rememberImpression(item.post.id, {
        impressionId: item.impression_id,
        fromPostId: postId,
      });
    }
    router.push(`/posts/${item.post.id}`);
  };

  return (
    <AppShell>
      <section className="space-y-6">
        <div className="flex items-center justify-between">
          <Link href={`/posts/${postId}`} className="ah-btn-ghost !px-0">
            ← Quay lại bài viết
          </Link>
        </div>

        <header className="space-y-1.5">
          <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Truyện song song</h1>
          <p className="text-sm text-[var(--text-secondary)]">
            Tối đa ba câu chuyện gần với điều bạn vừa viết, được giữ nguyên trong 24 giờ để bạn đọc thật chậm.
          </p>
        </header>

        {loading ? (
          <LoadingView label="Đang tìm những câu chuyện song song..." />
        ) : notFound ? (
          <NotFoundView message="Không tìm thấy bài viết này." backHref="/posts" backLabel="Về Bài của tôi" />
        ) : error ? (
          <ErrorNotice error={error} onRetry={() => void fetchSimilar()} />
        ) : data?.status === "pending_embedding" ? (
          <div className="ah-card p-8 text-center">
            <p className="font-editorial text-lg text-[var(--text-primary)]">
              {pollCount < MAX_PENDING_POLLS
                ? "Đang tìm những câu chuyện gần với bạn..."
                : "Hệ thống vẫn đang xử lý gợi ý cho bài viết này."}
            </p>
            <p className="mt-2 text-sm text-[var(--text-secondary)]">
              {pollCount < MAX_PENDING_POLLS
                ? "Chỉ mất thêm một chút thời gian thôi."
                : "Bạn có thể quay lại trang này sau vài phút nhé."}
            </p>
          </div>
        ) : data?.status === "no_match_yet" || !data || data.items.length === 0 ? (
          <div className="ah-card space-y-3 p-8 text-center">
            <p className="font-editorial text-xl text-[var(--text-primary)]">
              Chưa có câu chuyện nào đủ gần với câu chuyện của bạn.
            </p>
            <p className="mx-auto max-w-md text-sm leading-relaxed text-[var(--text-secondary)]">
              Khi có thêm người viết, bạn có thể quay lại sau. AFTERHOURS không đưa những câu chuyện ngẫu nhiên chỉ để
              lấp đầy chỗ trống.
            </p>
            <div className="pt-3">
              <Link href="/posts" className="ah-btn-secondary">
                Về Bài của tôi
              </Link>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            {data.items.slice(0, 3).map((item) => (
              <article key={item.impression_id} className="ah-card space-y-4 p-6">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-[var(--text-secondary)]">
                      {displayAuthorName(item.post.author)}
                    </span>
                    {item.post.topic && (
                      <>
                        <span aria-hidden="true">•</span>
                        <span>{item.post.topic.name}</span>
                      </>
                    )}
                  </div>
                  {item.resonated_by_me && (
                    <span className="rounded-full bg-[var(--accent-amber)]/14 px-2.5 py-0.5 text-[var(--accent-amber)]">
                      ✓ Mình cũng vậy
                    </span>
                  )}
                </div>

                <p className="font-editorial text-base leading-relaxed text-[var(--text-primary)]">
                  {makeExcerpt(item.post.content, 240)}
                </p>

                <div className="pt-1">
                  <button
                    type="button"
                    onClick={() => handleOpenStory(item)}
                    className="ah-btn-secondary"
                  >
                    Đọc câu chuyện này
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </AppShell>
  );
}

