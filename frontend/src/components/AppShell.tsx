"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/context";
import { useVisibilityPolling } from "@/lib/hooks";
import { AmbientSoundControl } from "./AmbientSoundBar";
import { LoadingView, RestrictedAccountView } from "./SystemStates";

const NAV_ITEMS = [
  { href: "/tonight", label: "Đêm nay" },
  { href: "/write", label: "Viết" },
  { href: "/bottle", label: "Biển Đêm" },
  { href: "/inbox", label: "Hộp thư" },
  { href: "/posts", label: "Bài của tôi" },
];

interface AppShellProps {
  children: React.ReactNode;
  /** If true, unverified users are redirected straight to /verify-pending. */
  requireVerified?: boolean;
}

export function AppShell({ children, requireVerified = false }: AppShellProps) {
  const { user, loading, restricted, logout, markRestricted } = useAuth();
  const pathname = usePathname();
  const router = useRouter();
  const [hasUnreadInbox, setHasUnreadInbox] = useState(false);
  const [hasDoorAction, setHasDoorAction] = useState(false);

  const checkIndicators = useCallback(async () => {
    if (!user || restricted || !user.email_verified) return;
    try {
      const [threadsRes, capsulesRes, doorsRes] = await Promise.all([
        api.listThreads({ limit: 30 }),
        api.listTimeCapsules(),
        api.listDoors(),
      ]);
      const unreadLetters = threadsRes.items.some((t) => t.unread_count > 0);
      const readyCapsules = capsulesRes.ready_count > 0;
      setHasUnreadInbox(unreadLetters || readyCapsules);
      setHasDoorAction((doorsRes.action_needed_count ?? 0) > 0);
    } catch (err) {
      if (err instanceof ApiError && err.code === "ACCOUNT_RESTRICTED") {
        markRestricted();
      }
    }
  }, [user, restricted, markRestricted]);

  useEffect(() => {
    void checkIndicators();
  }, [checkIndicators, pathname]);

  // 60-second indicator polling strictly when tab is visible.
  useVisibilityPolling(checkIndicators, 60_000, Boolean(user && !restricted && user.email_verified));

  useEffect(() => {
    if (loading) return;
    if (restricted) return;
    if (!user) {
      const next = pathname && pathname !== "/" ? `?next=${encodeURIComponent(pathname)}` : "";
      router.replace(`/login${next}`);
      return;
    }
    if (requireVerified && !user.email_verified) {
      router.replace("/verify-pending");
    }
  }, [loading, user, restricted, requireVerified, pathname, router]);

  if (loading) {
    return (
      <main className="ah-container">
        <LoadingView label="Đang mở không gian của bạn..." />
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
        <LoadingView label="Đang chuyển tới trang đăng nhập..." />
      </main>
    );
  }

  if (requireVerified && !user.email_verified) {
    return (
      <main className="ah-container">
        <LoadingView label="Đang chuyển tới màn chờ xác minh..." />
      </main>
    );
  }

  const isNavActive = (href: string): boolean => {
    if (pathname === href) return true;
    if (href === "/tonight" && pathname.startsWith("/doors")) return true;
    if (href === "/inbox" && (pathname.startsWith("/capsules") || pathname.startsWith("/threads"))) return true;
    if (href !== "/write" && href !== "/tonight" && pathname.startsWith(`${href}/`)) return true;
    return false;
  };

  return (
    <div className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-30 border-b border-[var(--border-subtle)] bg-[var(--bg-night)]/92 backdrop-blur-md">
        <div className="ah-container flex h-15 items-center justify-between gap-2">
          <Link
            href="/tonight"
            className="font-editorial text-lg tracking-[0.12em] text-[var(--text-primary)] no-underline"
          >
            AFTERHOURS
          </Link>

          <div className="flex items-center gap-1.5">
            <nav aria-label="Điều hướng chính" className="hidden items-center gap-0.5 md:flex">
              {NAV_ITEMS.map((item) => {
                const active = isNavActive(item.href);
                const showDot =
                  (item.href === "/inbox" && hasUnreadInbox) ||
                  (item.href === "/tonight" && hasDoorAction);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-current={active ? "page" : undefined}
                    className={`relative rounded-full px-3 py-2 text-sm no-underline transition-colors ${
                      active
                        ? "bg-[var(--bg-elevated)] font-medium text-[var(--accent-amber)]"
                        : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {item.label}
                    {showDot && (
                      <span
                        aria-label="Có hoạt động mới"
                        className="ml-1.5 inline-block h-2 w-2 rounded-full bg-[var(--accent-amber)] align-middle"
                      />
                    )}
                  </Link>
                );
              })}
            </nav>

            <AmbientSoundControl />

            <Link
              href="/settings"
              aria-current={pathname === "/settings" ? "page" : undefined}
              className={`rounded-full px-2.5 py-1.5 text-xs no-underline transition-colors ${
                pathname === "/settings"
                  ? "bg-[var(--bg-elevated)] font-medium text-[var(--accent-amber)]"
                  : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              }`}
            >
              Cài đặt
            </Link>
          </div>
        </div>
      </header>

      <main className="ah-container flex-1 pb-24 pt-6 sm:pb-12 sm:pt-8">{children}</main>

      {/* Mobile-first 5-column bottom navigation */}
      <nav
        aria-label="Điều hướng di động"
        className="ah-safe-bottom fixed inset-x-0 bottom-0 z-30 border-t border-[var(--border-subtle)] bg-[var(--bg-night)]/95 backdrop-blur-md md:hidden"
      >
        <div className="mx-auto grid max-w-lg grid-cols-5">
          {NAV_ITEMS.map((item) => {
            const active = isNavActive(item.href);
            const showDot =
              (item.href === "/inbox" && hasUnreadInbox) ||
              (item.href === "/tonight" && hasDoorAction);
            return (
              <Link
                key={item.href}
                href={item.href}
                aria-current={active ? "page" : undefined}
                className={`relative flex min-h-14 flex-col items-center justify-center px-1 text-[0.7rem] no-underline ${
                  active ? "font-semibold text-[var(--accent-amber)]" : "text-[var(--text-secondary)]"
                }`}
              >
                <span className="inline-flex items-center gap-1">
                  {item.label}
                  {showDot && (
                    <span
                      aria-label="Có hoạt động mới"
                      className="inline-block h-2 w-2 rounded-full bg-[var(--accent-amber)]"
                    />
                  )}
                </span>
              </Link>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
