"use client";

import React, { useState } from "react";
import { api, ApiError, type ReportReason, type ReportTargetType } from "@/lib/api";
import { REPORT_REASON_OPTIONS } from "@/lib/copy";
import { SupportBox } from "./SupportBox";
import { ErrorNotice } from "./SystemStates";

interface ReportModalProps {
  open: boolean;
  targetType: Extract<ReportTargetType, "post" | "message">;
  targetId: string;
  onClose: () => void;
}

export function ReportModal({ open, targetType, targetId, onClose }: ReportModalProps) {
  const [reason, setReason] = useState<ReportReason>("other");
  const [detail, setDetail] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  if (!open) return null;

  const handleClose = () => {
    setSubmitted(false);
    setError(null);
    setDetail("");
    setReason("other");
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await api.createReport({
        target_type: targetType,
        target_id: targetId,
        reason,
        detail,
      });
      setSubmitted(true);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "NETWORK_ERROR" }));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="report-modal-title"
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/70 p-4 sm:items-center"
    >
      <div className="ah-card max-h-[90dvh] w-full max-w-lg overflow-y-auto p-6">
        <div className="flex items-start justify-between gap-4">
          <h2 id="report-modal-title" className="font-editorial text-xl font-normal">
            Báo cáo nội dung
          </h2>
          <button
            type="button"
            onClick={handleClose}
            aria-label="Đóng hộp báo cáo"
            className="ah-btn-ghost !min-h-8 !px-2.5 text-sm"
          >
            Đóng
          </button>
        </div>

        {submitted ? (
          <div className="mt-5 space-y-5">
            <p className="text-sm leading-relaxed text-[var(--text-primary)]">
              Cảm ơn bạn. Chúng tôi sẽ xem xét.
            </p>
            {reason === "self_harm" && <SupportBox variant="prominent" />}
            <div className="flex justify-end">
              <button type="button" onClick={handleClose} className="ah-btn-primary">
                Xong
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            <fieldset className="space-y-2">
              <legend className="text-sm text-[var(--text-secondary)]">
                Điều gì khiến bạn lo ngại?
              </legend>
              <div className="space-y-2 pt-1">
                {REPORT_REASON_OPTIONS.map((opt) => (
                  <label
                    key={opt.value}
                    className="flex cursor-pointer items-start gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)] px-3.5 py-2.5 text-sm hover:border-[var(--border-strong)]"
                  >
                    <input
                      type="radio"
                      name="report-reason"
                      value={opt.value}
                      checked={reason === opt.value}
                      onChange={() => setReason(opt.value as ReportReason)}
                      className="mt-0.5 accent-[var(--accent-amber)]"
                    />
                    <span className="text-[var(--text-primary)]">{opt.label}</span>
                  </label>
                ))}
              </div>
            </fieldset>

            {reason === "self_harm" && (
              <SupportBox
                variant="prominent"
                heading="Nếu bạn đang lo cho ai đó hoặc chính mình"
              />
            )}

            <div className="space-y-1.5">
              <label htmlFor="report-detail" className="block text-sm text-[var(--text-secondary)]">
                Chi tiết thêm (không bắt buộc, tối đa 1000 ký tự)
              </label>
              <textarea
                id="report-detail"
                rows={3}
                maxLength={1000}
                value={detail}
                onChange={(e) => setDetail(e.target.value)}
                placeholder="Bạn có thể ghi ngắn gọn điều cần người vận hành lưu ý..."
                className="ah-input resize-y"
              />
            </div>

            <ErrorNotice error={error} />

            <div className="flex flex-wrap justify-end gap-2.5 pt-2">
              <button type="button" onClick={handleClose} className="ah-btn-secondary">
                Hủy
              </button>
              <button type="submit" disabled={submitting} className="ah-btn-primary">
                {submitting ? "Đang gửi..." : "Gửi báo cáo"}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}

