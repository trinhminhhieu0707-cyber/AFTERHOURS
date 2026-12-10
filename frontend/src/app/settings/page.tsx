"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError, type SessionItem } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { formatLocalDateTime } from "@/lib/copy";
import { AppShell } from "@/components/AppShell";
import { SupportBox } from "@/components/SupportBox";
import { ErrorNotice, LoadingView } from "@/components/SystemStates";

export default function SettingsPage() {
  const router = useRouter();
  const { user, logout, refresh } = useAuth();

  const [nickname, setNickname] = useState("");
  const [avatarUrl, setAvatarUrl] = useState("");
  const [bio, setBio] = useState("");
  const [profileLoading, setProfileLoading] = useState(true);
  const [savingProfile, setSavingProfile] = useState(false);
  const [profileSaved, setProfileSaved] = useState(false);
  const [profileError, setProfileError] = useState<ApiError | null>(null);

  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionsError, setSessionsError] = useState<ApiError | null>(null);
  const [revokingId, setRevokingId] = useState<string | null>(null);

  const [showDelete, setShowDelete] = useState(false);
  const [deletePassword, setDeletePassword] = useState("");
  const [deletingAccount, setDeletingAccount] = useState(false);
  const [deleteError, setDeleteError] = useState<ApiError | null>(null);

  const loadData = useCallback(async () => {
    setProfileLoading(true);
    setSessionsLoading(true);
    try {
      const [prof, sess] = await Promise.all([api.getMyProfile(), api.listSessions()]);
      setNickname(prof.nickname);
      setAvatarUrl(prof.avatar_url ?? "");
      setBio(prof.bio ?? "");
      setSessions(sess.items);
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" });
      setProfileError(apiErr);
      setSessionsError(apiErr);
    } finally {
      setProfileLoading(false);
      setSessionsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingProfile(true);
    setProfileSaved(false);
    setProfileError(null);
    try {
      await api.updateMyProfile({
        nickname: nickname.trim(),
        avatar_url: avatarUrl.trim() ? avatarUrl.trim() : null,
        bio: bio.trim() ? bio.trim() : null,
      });
      await refresh();
      setProfileSaved(true);
    } catch (err) {
      if (err instanceof ApiError && err.code === "EMAIL_NOT_VERIFIED") {
        router.replace("/verify-pending");
        return;
      }
      setProfileError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setSavingProfile(false);
    }
  };

  const handleRevokeSession = async (sessionId: string, isCurrent: boolean) => {
    setRevokingId(sessionId);
    setSessionsError(null);
    try {
      await api.revokeSession(sessionId);
      if (isCurrent) {
        await logout();
        router.replace("/login");
        return;
      }
      setSessions((prev) => prev.filter((s) => s.id !== sessionId));
    } catch (err) {
      setSessionsError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setRevokingId(null);
    }
  };

  const handleDeleteAccount = async (e: React.FormEvent) => {
    e.preventDefault();
    setDeletingAccount(true);
    setDeleteError(null);
    try {
      await api.deleteAccount(deletePassword);
      await logout();
      router.replace("/");
    } catch (err) {
      setDeleteError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setDeletingAccount(false);
    }
  };

  return (
    <AppShell>
      <section className="space-y-6">
        <header className="space-y-1">
          <h1 className="font-editorial text-2xl font-normal sm:text-3xl">Cài đặt</h1>
          {user && <p className="text-sm text-[var(--text-secondary)]">Tài khoản: {user.email}</p>}
        </header>

        {/* Hồ sơ */}
        <section className="ah-card p-6">
          <h2 className="font-editorial text-xl font-normal">Hồ sơ của bạn</h2>
          <p className="mt-1 text-xs leading-relaxed text-[var(--text-muted)]">
            Tên gọi (nickname) chỉ hiển thị khi bạn tắt chế độ ẩn danh ở một bài. Người khác không xem được trang hồ sơ
            của bạn.
          </p>

          {profileLoading ? (
            <LoadingView label="Đang tải hồ sơ..." />
          ) : (
            <form onSubmit={handleSaveProfile} className="mt-5 space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="set-nick" className="block text-sm font-medium">
                  Tên gọi (3–30 ký tự)
                </label>
                <input
                  id="set-nick"
                  type="text"
                  required
                  minLength={3}
                  maxLength={30}
                  value={nickname}
                  onChange={(e) => setNickname(e.target.value)}
                  className="ah-input"
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="set-avatar" className="block text-sm text-[var(--text-secondary)]">
                  Đường dẫn ảnh đại diện (không bắt buộc)
                </label>
                <input
                  id="set-avatar"
                  type="url"
                  maxLength={500}
                  placeholder="https://..."
                  value={avatarUrl}
                  onChange={(e) => setAvatarUrl(e.target.value)}
                  className="ah-input"
                />
              </div>

              <div className="space-y-1.5">
                <label htmlFor="set-bio" className="block text-sm text-[var(--text-secondary)]">
                  Đôi dòng giới thiệu riêng tư (không bắt buộc, tối đa 300 ký tự)
                </label>
                <textarea
                  id="set-bio"
                  rows={3}
                  maxLength={300}
                  value={bio}
                  onChange={(e) => setBio(e.target.value)}
                  className="ah-input resize-y"
                />
              </div>

              <ErrorNotice error={profileError} />

              {profileSaved && (
                <p role="status" className="text-xs text-[var(--accent-sage)]">
                  Đã lưu thay đổi hồ sơ.
                </p>
              )}

              <button type="submit" disabled={savingProfile} className="ah-btn-primary">
                {savingProfile ? "Đang lưu..." : "Lưu thay đổi"}
              </button>
            </form>
          )}
        </section>

        {/* Phiên đăng nhập */}
        <section className="ah-card p-6">
          <h2 className="font-editorial text-xl font-normal">Phiên đăng nhập</h2>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            Bạn có thể thu hồi các thiết bị không còn sử dụng.
          </p>

          <ErrorNotice error={sessionsError} />

          {sessionsLoading ? (
            <LoadingView label="Đang tải danh sách phiên..." />
          ) : (
            <ul className="mt-4 space-y-2.5">
              {sessions.map((s) => (
                <li
                  key={s.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-4 py-3 text-sm"
                >
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="font-medium text-[var(--text-primary)]">
                        {s.user_agent ? s.user_agent.slice(0, 64) : "Trình duyệt"}
                      </span>
                      {s.current && (
                        <span className="rounded-full bg-[var(--accent-amber)]/16 px-2 py-0.5 text-[0.7rem] text-[var(--accent-amber)]">
                          Phiên hiện tại
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-[var(--text-muted)]">
                      Đăng nhập: {formatLocalDateTime(s.created_at)} • Hoạt động gần nhất:{" "}
                      {formatLocalDateTime(s.last_seen_at)}
                    </p>
                  </div>

                  <button
                    type="button"
                    disabled={revokingId === s.id}
                    onClick={() => void handleRevokeSession(s.id, s.current)}
                    className="ah-btn-secondary !min-h-8 !px-3 !py-1 !text-xs"
                  >
                    {revokingId === s.id ? "Đang đóng..." : s.current ? "Đăng xuất phiên này" : "Thu hồi"}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Hỗ trợ & Pháp lý */}
        <SupportBox variant="compact" heading="Hỗ trợ khi bạn cần lắng nghe" />

        <section className="ah-card space-y-4 p-6 text-sm text-[var(--text-secondary)]">
          <div className="flex flex-wrap gap-4">
            <Link href="/terms" className="underline decoration-[var(--border-strong)] hover:text-[var(--text-primary)]">
              Điều khoản sử dụng
            </Link>
            <Link href="/privacy" className="underline decoration-[var(--border-strong)] hover:text-[var(--text-primary)]">
              Chính sách riêng tư
            </Link>
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            Cần hỗ trợ tài khoản trong bản thử nghiệm kín? Hãy nhắn trực tiếp cho người vận hành đã gửi mã mời cho bạn.
          </p>
          <div className="pt-1">
            <button
              type="button"
              onClick={async () => {
                await logout();
                router.replace("/");
              }}
              className="ah-btn-secondary"
            >
              Đăng xuất
            </button>
          </div>
        </section>

        {/* Xóa tài khoản */}
        <section className="rounded-2xl border border-[rgba(223,144,144,0.28)] bg-[var(--bg-surface)] p-6">
          <h2 className="font-editorial text-xl font-normal text-[var(--accent-rose)]">Xóa tài khoản</h2>
          <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
            Thông tin cá nhân sẽ bị xóa ngay lập tức; toàn bộ bài viết chuyển sang trạng thái đã xóa; cuộc trao đổi đang mở
            sẽ đóng lại; nội dung bài viết và thư sẽ được ghi đè sau 30 ngày; bản sao lưu cơ sở dữ liệu có thể giữ tối đa
            30 ngày rồi tự động xóa. Thao tác này không thể hoàn tác.
          </p>

          {!showDelete ? (
            <div className="mt-4">
              <button
                type="button"
                onClick={() => setShowDelete(true)}
                className="ah-btn-danger"
              >
                Tôi muốn xóa tài khoản
              </button>
            </div>
          ) : (
            <form onSubmit={handleDeleteAccount} className="mt-4 space-y-4">
              <div className="space-y-1.5">
                <label htmlFor="del-pw" className="block text-sm text-[var(--text-primary)]">
                  Nhập mật khẩu hiện tại để xác nhận xóa vĩnh viễn
                </label>
                <input
                  id="del-pw"
                  type="password"
                  required
                  value={deletePassword}
                  onChange={(e) => setDeletePassword(e.target.value)}
                  className="ah-input"
                />
              </div>

              <ErrorNotice error={deleteError} />

              <div className="flex flex-wrap gap-2.5">
                <button type="submit" disabled={deletingAccount} className="ah-btn-danger">
                  {deletingAccount ? "Đang xóa tài khoản..." : "Xác nhận xóa tài khoản"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setShowDelete(false);
                    setDeletePassword("");
                    setDeleteError(null);
                  }}
                  className="ah-btn-secondary"
                >
                  Giữ lại tài khoản
                </button>
              </div>
            </form>
          )}
        </section>
      </section>
    </AppShell>
  );
}

