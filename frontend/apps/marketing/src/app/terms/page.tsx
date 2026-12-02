import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Terms of Service",
  description:
    "Platform usage terms for WiFlow ISP operations software and the public interactive demonstration environment.",
};

export default function TermsPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-16 sm:px-6 lg:px-8">
      <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">Legal</p>
      <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900">Terms of Service</h1>
      <p className="mt-4 text-sm leading-relaxed text-slate-600">
        These terms govern access to the WiFlow public website and interactive product
        demonstration. Commercial deployments are governed by a separate ISP service agreement.
      </p>

      <div className="mt-8 space-y-6 text-sm leading-relaxed text-slate-700">
        <section>
          <h2 className="text-base font-semibold text-slate-900">1. Illustrative Demo Environment</h2>
          <p className="mt-2">
            Product previews and the guided workspace demo use deterministic, synthetic data solely
            to illustrate platform workflows. Demo actions do not initiate real financial
            settlements, live router provisioning, or production service commitments.
          </p>
        </section>

        <section>
          <h2 className="text-base font-semibold text-slate-900">2. Direct-Merchant Responsibility</h2>
          <p className="mt-2">
            In production deployments, each ISP operator is responsible for maintaining valid
            merchant agreements and credentials with its payment providers (such as Safaricom
            Daraja and Pesapal) and for configuring its local MikroTik/FreeRADIUS infrastructure.
          </p>
        </section>

        <section>
          <h2 className="text-base font-semibold text-slate-900">3. Commercial Onboarding</h2>
          <p className="mt-2">
            Pricing, router capacity tiers, and service terms are established during commercial
            onboarding. Visit{" "}
            <Link href="/pricing" className="font-semibold text-sky-700 hover:underline">
              Pricing &amp; Plans
            </Link>{" "}
            or{" "}
            <Link href="/contact" className="font-semibold text-sky-700 hover:underline">
              Request a Demo
            </Link>{" "}
            for deployment details.
          </p>
        </section>
      </div>
    </div>
  );
}
