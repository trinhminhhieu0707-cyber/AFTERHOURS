import { NotFoundView } from "@/components/SystemStates";

export default function GlobalNotFoundPage() {
  return (
    <main className="ah-container py-12">
      <NotFoundView backHref="/" backLabel="Về trang chủ" />
    </main>
  );
}

