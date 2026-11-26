import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Wi-Fi Captive Portal — WiFiFlow",
  description: "Connect to Wi-Fi with a voucher or internet package",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">{children}</body>
    </html>
  );
}
