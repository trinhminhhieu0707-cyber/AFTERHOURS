"use client";

import React, { useState } from "react";
import type { SupportResourcesResponse } from "@/lib/api";
import { useSupport } from "@/lib/context";

const FALLBACK_SUPPORT_MESSAGE =
  "Nếu lúc này bạn đang thấy quá nặng nề hoặc không an toàn, bạn không cần phải chịu đựng một mình. Hãy liên hệ với người thân, bạn bè đáng tin cậy hoặc dịch vụ hỗ trợ khẩn cấp tại nơi bạn sinh sống để nhận được sự lắng nghe và giúp đỡ kịp thời.";

interface SupportBoxProps {
  /** Override payload (e.g. from API `post.support` or `message.support`). */
  payload?: SupportResourcesResponse | null;
  /** `compact` = unobtrusive collapsible bar; `prominent` = always-open warm card. */
  variant?: "compact" | "prominent";
  heading?: string;
}

export function SupportBox({ payload, variant = "compact", heading }: SupportBoxProps) {
  const { support } = useSupport();
  const [open, setOpen] = useState(variant === "prominent");

  const resolved = payload ?? support;
  const message = resolved?.message?.trim() || FALLBACK_SUPPORT_MESSAGE;
  const items = resolved?.items ?? [];

  if (variant === "compact") {
    return (
      <aside
        aria-label="Hỗ trợ khi cần lắng nghe"
        className="rounded-2xl border border-[var(--border-support)] bg-[var(--bg-support)] px-4 py-3 text-sm"
      >
        <button
          type="button"
          onClick={() => setOpen((prev) => !prev)}
          aria-expanded={open}
          className="flex w-full items-center justify-between gap-3 text-left font-medium text-[var(--accent-sage)]"
        >
          <span>{heading || "Cần được lắng nghe lúc này?"}</span>
          <span aria-hidden="true" className="text-xs text-[var(--text-secondary)]">
            {open ? "Thu gọn" : "Xem thêm"}
          </span>
        </button>

        {open && (
          <div className="mt-3 space-y-3 border-t border-[var(--border-support)] pt-3 text-[var(--text-primary)]">
            <p className="leading-relaxed text-[var(--text-secondary)]">{message}</p>
            {items.length > 0 && (
              <ul className="space-y-2.5">
                {items.map((item, idx) => (
                  <li
                    key={`${item.name}-${idx}`}
                    className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-2.5"
                  >
                    <div className="font-medium text-[var(--text-primary)]">{item.name}</div>
                    <p className="mt-0.5 text-xs text-[var(--text-secondary)]">{item.description}</p>
                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--accent-sage)]">
                      <span>Liên hệ: {item.contact}</span>
                      {item.hours && <span>Thời gian: {item.hours}</span>}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </aside>
    );
  }

  return (
    <aside
      role="region"
      aria-label="Thông tin hỗ trợ"
      className="rounded-2xl border border-[var(--border-support)] bg-[var(--bg-support)] p-5"
    >
      <h2 className="font-editorial text-lg font-normal text-[var(--accent-sage)]">
        {heading || "Bạn không phải đi qua lúc này một mình"}
      </h2>
      <p className="mt-2.5 leading-relaxed text-[var(--text-primary)]">{message}</p>
      {items.length > 0 && (
        <ul className="mt-4 space-y-3">
          {items.map((item, idx) => (
            <li
              key={`${item.name}-${idx}`}
              className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-4 py-3"
            >
              <div className="font-medium text-[var(--text-primary)]">{item.name}</div>
              <p className="mt-0.5 text-sm text-[var(--text-secondary)]">{item.description}</p>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm text-[var(--accent-sage)]">
                <span>Liên hệ: {item.contact}</span>
                {item.hours && <span>Thời gian: {item.hours}</span>}
              </div>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}

