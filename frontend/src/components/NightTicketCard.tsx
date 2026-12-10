"use client";

import React, { useState } from "react";
import type { NightTicketResponse } from "@/lib/api";

function wrapCanvasText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number
): string[] {
  const words = text.split(/\s+/);
  const lines: string[] = [];
  let current = "";
  for (const w of words) {
    const candidate = current ? `${current} ${w}` : w;
    if (ctx.measureText(candidate).width <= maxWidth) {
      current = candidate;
    } else {
      if (current) lines.push(current);
      current = w;
    }
  }
  if (current) lines.push(current);
  return lines;
}

/**
 * Pure local HTML5 Canvas renderer for the shareable 9:16 Night Ticket Story PNG.
 * Zero third-party fonts, images, or APIs; contains strictly zero PII or private post text.
 */
function downloadNightTicketPng(ticket: NightTicketResponse): void {
  const width = 1080;
  const height = 1920;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  // 1. Deep night sky gradient background
  const bg = ctx.createLinearGradient(0, 0, 0, height);
  bg.addColorStop(0, "#0b0e17");
  bg.addColorStop(0.55, "#111728");
  bg.addColorStop(1, "#0b0d14");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, width, height);

  // Subtle warm radial moonlight glow
  const glow = ctx.createRadialGradient(width * 0.5, 300, 40, width * 0.5, 300, 520);
  glow.addColorStop(0, "rgba(224, 173, 103, 0.18)");
  glow.addColorStop(1, "rgba(224, 173, 103, 0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, width, 900);

  // Deterministic quiet starfield
  for (let i = 0; i < 65; i += 1) {
    const sx = ((i * 197 + 43) % (width - 80)) + 40;
    const sy = ((i * 313 + 71) % (height - 160)) + 80;
    const r = (i % 3) * 0.7 + 0.8;
    ctx.fillStyle = `rgba(241, 232, 214, ${0.14 + (i % 5) * 0.08})`;
    ctx.beginPath();
    ctx.arc(sx, sy, r, 0, Math.PI * 2);
    ctx.fill();
  }

  // 2. Main boarding-pass / post-office ticket card
  const cardX = 92;
  const cardY = 230;
  const cardW = width - cardX * 2;
  const cardH = 1430;
  const radius = 38;

  ctx.fillStyle = "#161b2a";
  ctx.strokeStyle = "rgba(224, 173, 103, 0.36)";
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.roundRect(cardX, cardY, cardW, cardH, radius);
  ctx.fill();
  ctx.stroke();

  // Inner fine border
  ctx.strokeStyle = "rgba(241, 232, 214, 0.09)";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.roundRect(cardX + 22, cardY + 22, cardW - 44, cardH - 44, radius - 12);
  ctx.stroke();

  // Header brand + ticket number
  ctx.fillStyle = "#e0ad67";
  ctx.font = '600 26px "Segoe UI", system-ui, sans-serif';
  ctx.fillText("AFTERHOURS · BƯU ĐIỆN ĐÊM", cardX + 64, cardY + 104);

  ctx.textAlign = "right";
  ctx.fillStyle = "#9aa4bc";
  ctx.font = '500 26px ui-monospace, "Consolas", monospace';
  ctx.fillText(`VÉ ${ticket.ticket_no}`, cardX + cardW - 64, cardY + 104);
  ctx.textAlign = "left";

  // Crescent moon emblem + main headline
  ctx.fillStyle = "#f4ede1";
  ctx.font = '400 66px Georgia, "Times New Roman", serif';
  ctx.fillText("Vé của một đêm", cardX + 64, cardY + 228);
  ctx.fillText("không ngủ một mình.", cardX + 64, cardY + 308);

  // Meta grid (3 columns)
  const metaY = cardY + 412;
  const cols = [
    { label: "CA ĐÊM NGÀY", value: ticket.night_date },
    { label: "GIỜ GHÉ THĂM", value: `${ticket.checked_in_time} (VN)` },
    { label: "HÀNH TRÌNH", value: `Đêm thứ ${ticket.night_count}` },
  ];
  const colW = (cardW - 128) / 3;
  cols.forEach((c, idx) => {
    const x = cardX + 64 + idx * colW;
    ctx.fillStyle = "#7e89a3";
    ctx.font = '600 22px "Segoe UI", system-ui, sans-serif';
    ctx.fillText(c.label, x, metaY);
    ctx.fillStyle = "#f4ede1";
    ctx.font = '600 32px "Segoe UI", system-ui, sans-serif';
    ctx.fillText(c.value, x, metaY + 46);
  });

  // Mood stamp box
  const moodY = cardY + 528;
  ctx.fillStyle = "rgba(224, 173, 103, 0.12)";
  ctx.strokeStyle = "rgba(224, 173, 103, 0.42)";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.roundRect(cardX + 64, moodY, cardW - 128, 122, 22);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#e0ad67";
  ctx.font = '600 22px "Segoe UI", system-ui, sans-serif';
  ctx.fillText("TÂM TRẠNG ÁNH ĐÈN ĐÊM NAY", cardX + 98, moodY + 46);
  ctx.fillStyle = "#f4ede1";
  ctx.font = '400 40px Georgia, "Times New Roman", serif';
  ctx.fillText(`✦  ${ticket.mood_label}`, cardX + 98, moodY + 98);

  // Summary highlights (strictly zero private text!)
  let curY = cardY + 730;
  ctx.fillStyle = "#8f9bb5";
  ctx.font = '600 22px "Segoe UI", system-ui, sans-serif';
  ctx.fillText("NHẬT KÝ CA ĐÊM (ẨN DANH)", cardX + 64, curY);
  curY += 54;

  ctx.fillStyle = "#e3dccf";
  ctx.font = '400 33px "Segoe UI", system-ui, sans-serif';
  for (const item of ticket.summary_lines.slice(0, 4)) {
    const wrapped = wrapCanvasText(ctx, `•  ${item}`, cardW - 140);
    for (const ln of wrapped) {
      ctx.fillText(ln, cardX + 64, curY);
      curY += 46;
    }
    curY += 14;
  }

  // Perforated tear line
  const perfY = cardY + 1090;
  ctx.save();
  ctx.setLineDash([12, 12]);
  ctx.strokeStyle = "rgba(224, 173, 103, 0.35)";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(cardX + 36, perfY);
  ctx.lineTo(cardX + cardW - 36, perfY);
  ctx.stroke();
  ctx.restore();

  // Ticket side notches
  ctx.fillStyle = "#0f1423";
  ctx.beginPath();
  ctx.arc(cardX, perfY, 26, 0, Math.PI * 2);
  ctx.arc(cardX + cardW, perfY, 26, 0, Math.PI * 2);
  ctx.fill();

  // Closing poetic quote
  const quoteLines = wrapCanvasText(ctx, `“${ticket.closing_quote}”`, cardW - 140);
  let qY = perfY + 86;
  ctx.fillStyle = "#f4ede1";
  ctx.font = 'italic 400 35px Georgia, "Times New Roman", serif';
  for (const ln of quoteLines) {
    ctx.fillText(ln, cardX + 64, qY);
    qY += 50;
  }

  // Footer stamp
  ctx.fillStyle = "#7e89a3";
  ctx.font = '500 24px "Segoe UI", system-ui, sans-serif';
  ctx.fillText("Mở đèn mỗi đêm 22:00 – 05:00  •  Không thuật toán · Không định danh", cardX + 64, cardY + cardH - 58);

  const link = document.createElement("a");
  link.download = `afterhours-ve-dem-${ticket.night_date}.png`;
  link.href = canvas.toDataURL("image/png");
  link.click();
}

export function NightTicketCard({ ticket }: { ticket: NightTicketResponse }) {
  const [downloaded, setDownloaded] = useState(false);

  const handleDownload = () => {
    downloadNightTicketPng(ticket);
    setDownloaded(true);
    window.setTimeout(() => setDownloaded(false), 3000);
  };

  return (
    <div className="ah-card relative overflow-hidden border-[var(--accent-amber)]/35 p-6 sm:p-7">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="uppercase tracking-[0.16em] text-[var(--accent-amber)]">
          ✦ Vé Đêm AFTERHOURS
        </span>
        <span className="font-mono text-[var(--text-muted)]">
          {ticket.ticket_no} · Đêm thứ {ticket.night_count}
        </span>
      </div>

      <div className="mt-4 grid gap-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-elevated)]/65 p-4 text-xs sm:grid-cols-3">
        <div>
          <span className="block text-[var(--text-muted)]">Ca đêm ngày</span>
          <strong className="mt-0.5 block text-sm font-medium text-[var(--text-primary)]">
            {ticket.night_date}
          </strong>
        </div>
        <div>
          <span className="block text-[var(--text-muted)]">Giờ ghé thăm</span>
          <strong className="mt-0.5 block text-sm font-medium text-[var(--text-primary)]">
            {ticket.checked_in_time} (VN)
          </strong>
        </div>
        <div>
          <span className="block text-[var(--text-muted)]">Ánh đèn đêm nay</span>
          <strong className="mt-0.5 block text-sm font-medium text-[var(--accent-amber)]">
            {ticket.mood_label}
          </strong>
        </div>
      </div>

      <ul className="mt-4 space-y-1.5 text-sm text-[var(--text-secondary)]">
        {ticket.summary_lines.map((line, i) => (
          <li key={i}>• {line}</li>
        ))}
      </ul>

      <div className="my-5 border-t border-dashed border-[var(--accent-amber)]/30" />

      <blockquote className="font-editorial text-base italic leading-relaxed text-[var(--text-primary)]">
        “{ticket.closing_quote}”
      </blockquote>

      <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <span className="text-xs text-[var(--text-muted)]">
          Ảnh xuất cục bộ trên máy bạn — tuyệt đối không chứa nội dung riêng tư hay tên tài khoản.
        </span>
        <button type="button" onClick={handleDownload} className="ah-btn-primary !min-h-9 !px-4 !text-xs">
          {downloaded ? "✓ Đã lưu ảnh Vé Đêm (PNG)" : "Tải ảnh Vé Đêm (PNG · Story)"}
        </button>
      </div>
    </div>
  );
}

