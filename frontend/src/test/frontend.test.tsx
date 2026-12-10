import fs from "node:fs";
import path from "node:path";
import React from "react";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, clearMemoryCsrfToken } from "@/lib/api";
import { AppProviders } from "@/lib/context";
import {
  ANONYMOUS_LABEL,
  displayAuthorName,
  formatCountdown,
  mapErrorCodeToMessage,
  POST_STATUS_LABELS,
  RESONANCE_MOODS,
} from "@/lib/copy";
import { useIdempotencyKey, useVisibilityPolling } from "@/lib/hooks";
import { AmbientSoundControl } from "@/components/AmbientSoundBar";
import { NightTicketCard } from "@/components/NightTicketCard";
import { ReportModal } from "@/components/ReportModal";
import { SupportBox } from "@/components/SupportBox";

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  clearMemoryCsrfToken();
  document.cookie = "ah_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
});

describe("API client CSRF, Idempotency-Key, and error parsing", () => {
  it("attaches X-CSRF-Token from ah_csrf cookie on authenticated writes and omits it on public auth endpoints", async () => {
    document.cookie = "ah_csrf=csrf-token-xyz; path=/";
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ id: "p1", status: "in_review" }), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        })
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    await api.createPost(
      { type: "story", content: "Hello night", is_anonymous: true, topic_id: null, allow_proxy_reply: false },
      "idem-uuid-1"
    );

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url1, init1] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url1).toBe("/api/v1/posts");
    expect(init1.credentials).toBe("include");
    const h1 = init1.headers as Record<string, string>;
    expect(h1["X-CSRF-Token"]).toBe("csrf-token-xyz");
    expect(h1["Idempotency-Key"]).toBe("idem-uuid-1");

    await api.login({ email: "member@afterhours.example", password: "DevMemberPassword123!" });
    const [, init2] = fetchMock.mock.calls[1] as [string, RequestInit];
    const h2 = init2.headers as Record<string, string>;
    expect(h2["X-CSRF-Token"]).toBeUndefined();
  });

  it("parses error.code, details, request_id, and Retry-After cleanly", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "RATE_LIMITED",
            message: "Server raw English message",
            details: null,
            request_id: "req-abc-123",
          },
        }),
        {
          status: 429,
          headers: { "Content-Type": "application/json", "Retry-After": "180" },
        }
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    let caught: unknown = null;
    try {
      await api.listMyPosts();
    } catch (e) {
      caught = e;
    }
    expect(caught).toBeInstanceOf(ApiError);
    const err = caught as ApiError;
    expect(err.code).toBe("RATE_LIMITED");
    expect(err.requestId).toBe("req-abc-123");
    expect(err.retryAfterSeconds).toBe(180);
    expect(
      mapErrorCodeToMessage(err.code, { retryAfterSeconds: err.retryAfterSeconds })
    ).toContain("3 phút");
  });
});

describe("Copy & privacy semantics", () => {
  it("always labels anonymous authors as Một người lạ and omits punitive status for crisis", () => {
    expect(displayAuthorName(null)).toBe(ANONYMOUS_LABEL);
    expect(displayAuthorName(undefined)).toBe("Một người lạ");
    expect(displayAuthorName({ nickname: "dem_khuya" })).toBe("dem_khuya");
    expect(POST_STATUS_LABELS.crisis).toBeNull();
    expect(RESONANCE_MOODS.map((m) => m.kind)).toEqual(["me_too", "warm_hug", "thank_you"]);
  });

  it(" renders AmbientSoundControl presets locally without external requests", () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ message: "Hỗ trợ", items: [] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AppProviders>
        <AmbientSoundControl />
      </AppProviders>
    );

    fireEvent.click(screen.getByRole("button", { name: /Không gian âm thanh nền/i }));
    expect(screen.getByText("Mưa đêm")).toBeInTheDocument();
    expect(screen.getByText("Lửa ấm")).toBeInTheDocument();
    expect(screen.getByText("Đêm tĩnh")).toBeInTheDocument();
  });

  it("maps invite_code validation, hard-rule validation, and ACTION_NOT_ALLOWED generically", () => {
    expect(
      mapErrorCodeToMessage("VALIDATION_ERROR", { details: { field: "invite_code" } })
    ).toBe("Mã mời không hợp lệ hoặc không còn dùng được.");
    expect(
      mapErrorCodeToMessage("VALIDATION_ERROR", { details: { rule_categories: ["personal_info"] } })
    ).toContain("thông tin liên hệ");
    expect(formatCountdown(3661)).toBe("01:01:01");
    const blockedText = mapErrorCodeToMessage("ACTION_NOT_ALLOWED");
    expect(blockedText).toBe("Không thể thực hiện hành động này.");
    expect(blockedText.toLowerCase()).not.toContain("chặn");
  });

  it("renders NightTicketCard strictly from non-PII summary fields", () => {
    render(
      <NightTicketCard
        ticket={{
          ticket_no: "AH-0007",
          night_date: "2026-07-01",
          checked_in_time: "23:42",
          night_count: 7,
          mood_key: "sleepless",
          mood_label: "Mất ngủ",
          summary_lines: ["Đã thả 1 lá thư thất lạc vào Bưu Điện Đêm"],
          closing_quote: "Đêm dài hơn khi đi một mình.",
        }}
      />
    );
    expect(screen.getByText(/AH-0007/)).toBeInTheDocument();
    expect(screen.getByText(/Đêm thứ 7/)).toBeInTheDocument();
    expect(screen.getByText(/Tải ảnh Vé Đêm/)).toBeInTheDocument();
  });
});

describe("useIdempotencyKey and useVisibilityPolling", () => {
  it("reuses UUID on identical content and rotates on content change", () => {
    const { result, rerender } = renderHook(({ sig }) => useIdempotencyKey(sig), {
      initialProps: { sig: "story|true||hello" },
    });
    const firstKey = result.current.key;
    expect(firstKey.length).toBeGreaterThan(10);

    // Same signature -> identical key (retry safety)
    rerender({ sig: "story|true||hello" });
    expect(result.current.key).toBe(firstKey);

    // Changed content -> brand-new UUID
    rerender({ sig: "story|true||hello world" });
    expect(result.current.key).not.toBe(firstKey);
  });

  it("polls every 60s when visible and pauses immediately when tab is hidden", () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => visibility,
    });

    const cb = vi.fn();
    renderHook(() => useVisibilityPolling(cb, 60_000, true));

    vi.advanceTimersByTime(60_000);
    expect(cb).toHaveBeenCalledTimes(1);

    // Hide tab -> no more polling ticks
    visibility = "hidden";
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    vi.advanceTimersByTime(180_000);
    expect(cb).toHaveBeenCalledTimes(1);

    // Visible again -> immediate refresh + resumes interval
    visibility = "visible";
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(cb).toHaveBeenCalledTimes(2);
    vi.advanceTimersByTime(60_000);
    expect(cb).toHaveBeenCalledTimes(3);
  });
});

describe("SupportBox and ReportModal", () => {
  it("renders only message when items is empty (no empty list)", () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ message: "Lời nhắn hỗ trợ ấm áp.", items: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AppProviders>
        <SupportBox
          variant="prominent"
          payload={{ message: "Lời nhắn hỗ trợ ấm áp.", items: [] }}
        />
      </AppProviders>
    );

    expect(screen.getByText("Lời nhắn hỗ trợ ấm áp.")).toBeInTheDocument();
    expect(screen.queryByRole("list")).not.toBeInTheDocument();
  });

  it("shows SupportBox when self_harm is selected in ReportModal and handles submit calmly", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/support-resources") {
        return Promise.resolve(
          new Response(JSON.stringify({ message: "Luôn có người lắng nghe bạn.", items: [] }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      if (url === "/api/v1/reports") {
        return Promise.resolve(
          new Response(JSON.stringify({ id: "rep-1" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          })
        );
      }
      return Promise.resolve(new Response(null, { status: 401 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <AppProviders>
        <ReportModal open={true} targetType="post" targetId="post-123" onClose={() => {}} />
      </AppProviders>
    );

    const selfHarmRadio = screen.getByLabelText(/tự làm tổn thương/i);
    fireEvent.click(selfHarmRadio);

    expect(
      await screen.findByText(/Nếu bạn đang lo cho ai đó hoặc chính mình/i)
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Gửi báo cáo" }));
    await waitFor(() => {
      expect(screen.getByText("Cảm ơn bạn. Chúng tôi sẽ xem xét.")).toBeInTheDocument();
    });
  });
});

describe("Static privacy hygiene checks", () => {
  it("contains zero browser draft persistence (localStorage/IndexedDB) and zero third-party fonts/analytics", () => {
    const srcRoot = path.resolve(__dirname, "..");
    const files: string[] = [];
    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          if (entry.name !== "test") walk(full);
        } else if (/\.(ts|tsx|css)$/.test(entry.name) && entry.name !== "api-types.ts") {
          files.push(full);
        }
      }
    };
    walk(srcRoot);
    expect(files.length).toBeGreaterThan(10);

    const forbidden = [
      /\blocalStorage\s*[.\[]/,
      /\bsessionStorage\s*[.\[]/,
      /\bindexedDB\s*[.\[]/i,
      /window\.localStorage/,
      /window\.sessionStorage/,
      /window\.indexedDB/i,
      /fonts\.googleapis\.com/,
      /fonts\.gstatic\.com/,
      /next\/font\/google/,
      /googletagmanager/,
      /google-analytics/,
      /posthog/i,
      /mixpanel/i,
    ];

    for (const file of files) {
      const content = fs.readFileSync(file, "utf-8");
      for (const pattern of forbidden) {
        expect(pattern.test(content), `Forbidden pattern ${pattern} found in ${file}`).toBe(false);
      }
    }
  });
});
