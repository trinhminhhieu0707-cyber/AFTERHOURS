import type { Metadata, Viewport } from "next";
import { AppProviders } from "@/lib/context";
import "./globals.css";

export const metadata: Metadata = {
  title: "AFTERHOURS — Bưu Điện Đêm",
  description:
    "Không gian ẩn danh 18+ cho những đêm mất ngủ: Bưu Điện Thư Thất Lạc, 3 Cánh Cửa đồng mở khóa, thư chậm và Vé Đêm.",
  manifest: "/manifest.webmanifest",
  icons: {
    icon: "/icon.svg",
    apple: "/icon.svg",
  },
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "AFTERHOURS",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#121116",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="vi">
      <body>
        <AppProviders>{children}</AppProviders>
      </body>
    </html>
  );
}
