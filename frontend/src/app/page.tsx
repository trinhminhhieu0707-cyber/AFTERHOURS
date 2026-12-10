import Link from "next/link";
import { DemoLoginButton } from "@/components/DemoLoginButton";

export default function LandingPage() {
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="ah-container flex h-16 items-center justify-between">
        <span className="font-editorial text-lg tracking-[0.14em] text-[var(--text-primary)]">
          AFTERHOURS
        </span>
        <div className="flex items-center gap-2">
          <Link href="/login" className="ah-btn-ghost">
            Đăng nhập
          </Link>
          <Link href="/register" className="ah-btn-secondary !min-h-9 !px-4 !text-sm">
            Đăng ký
          </Link>
        </div>
      </header>

      <main className="ah-container flex flex-1 flex-col justify-center py-10 sm:py-16">
        <div className="space-y-8">
          <div className="space-y-4">
            <p className="inline-flex items-center gap-2 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-surface)] px-3.5 py-1 text-xs text-[var(--accent-amber)]">
              <span>Chỉ dành cho 18+</span>
              <span aria-hidden="true">•</span>
              <span>Thử nghiệm kín (cần mã mời)</span>
            </p>

            <h1 className="font-editorial text-3xl font-normal leading-snug text-[var(--text-primary)] sm:text-4xl">
              Bưu Điện Đêm cho những điều khó nói — nơi người lạ thật sự còn thức cùng bạn.
            </h1>

            <p className="max-w-xl text-base leading-relaxed text-[var(--text-secondary)]">
              AFTERHOURS bật đèn mỗi tối từ 22:00 đến 05:00 (khóa mềm ban ngày). Không bảng tin vô tận, không lượt thích,
              không phô bày danh tính — chỉ có những lá thư thất lạc, 3 Cánh Cửa đồng mở khóa, và những bức thư chậm ấm áp.
            </p>
          </div>

          <section aria-label="Cách AFTERHOURS vận hành" className="grid gap-3.5 sm:grid-cols-3">
            <div className="ah-card p-5">
              <p className="text-xs uppercase tracking-[0.14em] text-[var(--accent-amber)]">1. Bưu Điện Thư Thất Lạc</p>
              <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
                Thả đi lá thư bạn không bao giờ dám gửi ngoài đời thật — và để một người lạ tử tế lắng nghe, hồi âm hộ.
              </p>
            </div>
            <div className="ah-card p-5">
              <p className="text-xs uppercase tracking-[0.14em] text-[var(--accent-amber)]">2. 3 Cánh Cửa Trong Bóng Tối</p>
              <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
                Cùng một người lạ đi qua 3 vòng câu hỏi sâu dần — cả hai gửi xong mới đồng thời mở khóa câu trả lời của nhau.
              </p>
            </div>
            <div className="ah-card p-5">
              <p className="text-xs uppercase tracking-[0.14em] text-[var(--accent-amber)]">3. Nhịp Đêm &amp; Vé Đêm</p>
              <p className="mt-2 text-sm leading-relaxed text-[var(--text-secondary)]">
                Thắp sáng ô cửa sổ đêm nay, lắng nghe tiếng mưa lửa cục bộ và giữ lại tấm Vé Đêm ẩn danh cho mỗi lần ghé thăm.
              </p>
            </div>
          </section>

          <section className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)]/70 p-5 text-sm leading-relaxed text-[var(--text-secondary)]">
            <p className="font-medium text-[var(--text-primary)]">Cam kết riêng tư</p>
            <p className="mt-1.5">
              Không nhúng công cụ theo dõi hay phông chữ bên thứ ba. Nội dung đang viết không được lưu vào trình duyệt.
              Người khác không bao giờ thấy email hay mã tài khoản của bạn. Trong giai đoạn thử nghiệm kín, bài và thư
              được người vận hành xem xét thủ công để giữ không gian an toàn.
            </p>
          </section>

          <div className="flex flex-wrap items-center gap-3 pt-1">
            <DemoLoginButton variant="primary" />
            <Link href="/register" className="ah-btn-primary">
              Đăng ký bằng mã mời
            </Link>
            <Link href="/login" className="ah-btn-secondary">
              Đã có tài khoản? Đăng nhập
            </Link>
          </div>
        </div>
      </main>

      <footer className="ah-container border-t border-[var(--border-subtle)] py-6 text-xs text-[var(--text-muted)]">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <span>AFTERHOURS — Bản thử nghiệm kín (18+)</span>
          <div className="flex items-center gap-4">
            <Link href="/terms" className="hover:text-[var(--text-primary)]">
              Điều khoản sử dụng
            </Link>
            <Link href="/privacy" className="hover:text-[var(--text-primary)]">
              Chính sách riêng tư
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}

