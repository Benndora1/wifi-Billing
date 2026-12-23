import type { Metadata } from "next";
import type { ReactNode } from "react";

import { SiteFooter } from "@/components/SiteFooter";
import { SiteHeader } from "@/components/SiteHeader";

import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "WiFlow — Multi-Tenant Wi-Fi Billing & ISP Operations Platform",
    template: "%s | WiFlow",
  },
  description:
    "Run your Wi-Fi hotspot or ISP business with automated M-Pesa and Pesapal billing, branded captive portals, MikroTik and FreeRADIUS provisioning, financial reconciliation, and NOC alerting.",
  openGraph: {
    title: "WiFlow — Multi-Tenant Wi-Fi Billing & ISP Operations Platform",
    description:
      "Multi-tenant ISP operations: branded captive portals, M-Pesa Daraja and Pesapal API 3.0 checkout, MikroTik and FreeRADIUS automation, reconciliation, and NOC visibility.",
    type: "website",
    siteName: "WiFlow",
  },
  twitter: {
    card: "summary_large_image",
    title: "WiFlow — Multi-Tenant Wi-Fi Billing & ISP Operations Platform",
    description:
      "Multi-tenant Wi-Fi billing, M-Pesa and Pesapal checkout, MikroTik/FreeRADIUS automation, reconciliation, and NOC operations.",
  },
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body className="flex min-h-screen flex-col bg-white text-slate-900 antialiased">
        <a
          href="#main-content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-sky-600 focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white"
        >
          Skip to main content
        </a>
        <SiteHeader />
        <main id="main-content" className="flex-1">
          {children}
        </main>
        <SiteFooter />
      </body>
    </html>
  );
}
