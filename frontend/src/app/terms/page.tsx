import Link from "next/link";
import { TERMS_VERSION } from "@/lib/copy";

export default function TermsPage() {
  return (
    <main className="ah-container py-10">
      <div className="mb-6">
        <Link href="/" className="ah-btn-ghost !px-0">
          ← Quay lại
        </Link>
      </div>

      <article className="ah-card space-y-5 p-6 sm:p-8">
        <header className="space-y-1.5 border-b border-[var(--border-subtle)] pb-4">
          <p className="text-xs uppercase tracking-[0.14em] text-[var(--text-muted)]">
            Phiên bản {TERMS_VERSION}
          </p>
          <h1 className="font-editorial text-2xl font-normal">Điều khoản sử dụng (Bản thử nghiệm kín)</h1>
        </header>

        <section className="space-y-3 text-sm leading-relaxed text-[var(--text-secondary)]">
          <h2 className="text-base font-medium text-[var(--text-primary)]">1. Đối tượng tham gia</h2>
          <p>
            AFTERHOURS chỉ dành cho người từ đủ 18 tuổi trở lên. Bằng việc đăng ký, bạn xác nhận mình đủ 18 tuổi và tự
            chịu trách nhiệm với nội dung mình chia sẻ.
          </p>

          <h2 className="pt-2 text-base font-medium text-[var(--text-primary)]">2. Nguyên tắc cộng đồng</h2>
          <p>
            Đây là không gian lắng nghe, tôn trọng và ẩn danh. Xin không đăng thông tin cá nhân, số điện thoại, tài khoản
            mạng xã hội hoặc địa chỉ của chính bạn hay người khác; không quấy rối, thù ghét, đe dọa, quảng cáo rác hoặc
            chia sẻ nội dung vi phạm pháp luật.
          </p>

          <h2 className="pt-2 text-base font-medium text-[var(--text-primary)]">3. Bản thử nghiệm kín & duyệt tay</h2>
          <p>
            Trong giai đoạn thử nghiệm kín, toàn bộ bài viết và thư qua lại đều được người vận hành xem xét thủ công
            (không kèm email hay tên tài khoản của bạn) trước khi hiển thị hoặc gửi đi. Thời gian giao thư thông thường là
            60–120 phút, nhưng có thể chậm hơn khi chờ duyệt.
          </p>

          <h2 className="pt-2 text-base font-medium text-[var(--text-primary)]">4. Giới hạn hỗ trợ</h2>
          <p>
            AFTERHOURS không phải dịch vụ y tế, tư vấn tâm lý chuyên nghiệp hay đường dây cấp cứu. Nếu bạn đang gặp khủng
            hoảng hoặc không an toàn, hãy liên hệ ngay với người thân đáng tin cậy hoặc dịch vụ khẩn cấp tại nơi bạn sinh
            sống.
          </p>
        </section>
      </article>
    </main>
  );
}

