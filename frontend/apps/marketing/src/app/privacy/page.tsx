import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Privacy Policy",
  description:
    "How WiFlow handles ISP operator data, subscriber billing records, and isolated public demo sessions.",
};

export default function PrivacyPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 sm:px-6 lg:px-8">
      <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">Legal</p>
      <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900">Privacy Policy</h1>
      <p className="mt-4 text-sm leading-relaxed text-slate-600">
        This summary describes how WiFlow handles operational data within the multi-tenant ISP
        platform and this public marketing website.
      </p>

      <div className="mt-8 space-y-6 text-sm leading-relaxed text-slate-700">
        <section>
          <h2 className="text-base font-semibold text-slate-900">1. Public Website &amp; Interactive Demo</h2>
          <p className="mt-2">
            The interactive demo at <code className="font-mono text-xs">/demo/workspace</code> runs
            entirely in your browser using synthetic sample data. It does not create real tenant
            accounts, process live payments, or transmit personal subscriber data to external
            payment gateways.
          </p>
        </section>

        <section>
          <h2 className="text-base font-semibold text-slate-900">2. Tenant Data Isolation</h2>
          <p className="mt-2">
            Within a deployed WiFlow environment, each ISP tenant controls its own subscriber,
            payment, and network records inside a Row-Level Security (RLS) isolated workspace.
          </p>
        </section>

        <section>
          <h2 className="text-base font-semibold text-slate-900">3. Minimized Subscriber Collection</h2>
          <p className="mt-2">
            Captive portal checkouts collect only the contact details required to initiate payment
            verification (such as an E.164 mobile number for M-Pesa STK Push or phone/email for
            Pesapal) and optional device identifiers supplied by the hotspot router.
          </p>
        </section>
      </div>

      <div className="mt-10 border-t border-slate-200 pt-6 text-xs text-slate-500">
        Questions about data handling?{" "}
        <Link href="/contact" className="font-semibold text-sky-700 hover:underline">
          Contact us
        </Link>
        .
      </div>
    </div>
  );
}
