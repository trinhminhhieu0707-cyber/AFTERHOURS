import Link from "next/link";

export default function PrivacyPage() {
  return (
    <main className="ah-container py-10">
      <div className="mb-6">
        <Link href="/" className="ah-btn-ghost !px-0">
          ← Quay lại
        </Link>
      </div>

      <article className="ah-card space-y-5 p-6 sm:p-8">
        <header className="space-y-1.5 border-b border-[var(--border-subtle)] pb-4">
          <p className="text-xs uppercase tracking-[0.14em] text-[var(--text-muted)]">AFTERHOURS</p>
          <h1 className="font-editorial text-2xl font-normal">Chính sách quyền riêng tư</h1>
        </header>

        <section className="space-y-3 text-sm leading-relaxed text-[var(--text-secondary)]">
          <h2 className="text-base font-medium text-[var(--text-primary)]">1. Ẩn danh & tối thiểu dữ liệu</h2>
          <p>
            Người dùng khác không bao giờ nhìn thấy email hay mã tài khoản của bạn. Khi bật chế độ ẩn danh (mặc định), bài
            viết của bạn chỉ hiển thị dưới tên «Một người lạ». Chúng tôi không nhúng công cụ phân tích, quảng cáo hay tài
            nguyên phông chữ của bên thứ ba.
          </p>

          <h2 className="pt-2 text-base font-medium text-[var(--text-primary)]">2. Không lưu bản nháp trong trình duyệt</h2>
          <p>
            Nội dung bạn đang gõ không được lưu vào localStorage, IndexedDB hay thanh địa chỉ. Khi đóng tab, nội dung chưa
            gửi sẽ mất để bảo vệ sự riêng tư của bạn.
          </p>

          <h2 className="pt-2 text-base font-medium text-[var(--text-primary)]">3. Xem xét nội dung trong bản thử nghiệm</h2>
          <p>
            Trong giai đoạn thử nghiệm kín, bài và thư được người vận hành xem xét thủ công qua công cụ nội bộ không hiển
            thị email hay nickname, và mọi lượt xem đều được ghi nhật ký kiểm toán.
          </p>

          <h2 className="pt-2 text-base font-medium text-[var(--text-primary)]">4. Xóa tài khoản & thời hạn lưu giữ</h2>
          <p>
            Khi bạn yêu cầu xóa tài khoản trong Cài đặt: thông tin cá nhân (email, mật khẩu, hồ sơ, phiên đăng nhập) được
            xóa sạch ngay lập tức; bài viết chuyển sang trạng thái đã xóa; cuộc trao đổi đang mở được đóng lại. Sau 30
            ngày, nội dung bài viết và thư được ghi đè bằng «[đã xóa]» (ngoại lệ duy nhất là nội dung đang thuộc hồ sơ xử
            lý vi phạm chưa đóng, sẽ được ghi đè 30 ngày sau khi hồ sơ đóng). Liên kết mã mời nội bộ (không chứa tên hay
            email) và nhật ký kiểm toán không chứa nội dung được giữ lại để chống lạm dụng.
          </p>
          <p>
            Các bản sao lưu cơ sở dữ liệu được giữ tối đa 30 ngày rồi tự động xóa.
          </p>
        </section>
      </article>
    </main>
  );
}

