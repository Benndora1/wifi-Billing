import { ArrowRight, CheckCircle2, HelpCircle } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { CtaBanner } from "@/components/CtaBanner";

export const metadata: Metadata = {
  title: "Pricing",
  description:
    "Flexible WiFlow SaaS plans tailored to your router fleet, sites, and active subscribers. Request a custom quote for your ISP or hotspot operation.",
};

const TIERS = [
  {
    name: "Starter Hotspot",
    audience: "For single-site hotspot operators and new Wi-Fi entrepreneurs.",
    pricingLabel: "Request a Quote",
    highlighted: false,
    features: [
      "Branded customer captive portal",
      "M-Pesa STK Push & voucher redemption",
      "MikroTik RouterOS & FreeRADIUS provisioning",
      "Immutable payment ledger & receipts",
      "Core subscriber & package management",
    ],
  },
  {
    name: "Growth ISP",
    audience: "For multi-site estates, campuses, and expanding regional ISPs.",
    pricingLabel: "Request a Quote",
    highlighted: true,
    features: [
      "Everything in Starter Hotspot",
      "Multi-site router fleet monitoring & NAS sync",
      "Automated reconciliation & bounded recovery",
      "NOC incident lifecycle & maintenance suppression",
      "Webhook & SMTP email alert channels",
      "Granular staff role-based access control (RBAC)",
    ],
  },
  {
    name: "Enterprise Network",
    audience: "For large regional ISPs requiring tailored onboarding and scale.",
    pricingLabel: "Custom Proposal",
    highlighted: false,
    features: [
      "Everything in Growth ISP",
      "Custom router, site, and subscriber allocations",
      "Dedicated onboarding & MikroTik migration support",
      "Custom domain & captive-portal allowlist setup",
      "Priority engineering & operational review",
    ],
  },
];

const FAQS = [
  {
    q: "How is WiFlow priced?",
    a: "Plans are scoped to your operational footprint — number of sites, managed MikroTik routers, and active subscriber capacity — so pricing scales with your network.",
  },
  {
    q: "Do we use our own Safaricom M-Pesa Paybill or Till?",
    a: "Yes. Each ISP tenant configures its own encrypted Daraja M-Pesa gateway credentials so subscriber payments settle directly into your business account.",
  },
  {
    q: "Can we evaluate WiFlow before committing?",
    a: "Yes. Request a guided demonstration to walk through the ISP Operations Console and branded Captive Portal tailored to your network topology.",
  },
];

export default function PricingPage() {
  return (
    <>
      <section className="border-b border-slate-200 bg-slate-50 py-16 sm:py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              Pricing &amp; Commercial Plans
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-5xl">
              Plans Sized to Your Sites, Routers &amp; Subscribers
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-600">
              Every ISP deployment has a different mix of hotspot sites, MikroTik routers, and
              subscriber volume. Share your network profile to receive a clear, tailored quote.
            </p>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
          {TIERS.map((tier) => (
            <div
              key={tier.name}
              className={`flex flex-col rounded-2xl border p-7 shadow-xs ${
                tier.highlighted
                  ? "border-sky-600 bg-white ring-2 ring-sky-600/20"
                  : "border-slate-200 bg-white"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-lg font-bold text-slate-900">{tier.name}</h2>
                {tier.highlighted && (
                  <span className="rounded-full bg-sky-100 px-2.5 py-0.5 text-xs font-semibold text-sky-800">
                    Recommended
                  </span>
                )}
              </div>
              <p className="mt-2 text-sm text-slate-600">{tier.audience}</p>

              <div className="mt-6 border-y border-slate-100 py-4">
                <p className="text-2xl font-bold tracking-tight text-slate-900">
                  {tier.pricingLabel}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  Tailored to sites, routers, and active subscriber capacity
                </p>
              </div>

              <ul className="mt-6 flex-1 space-y-3">
                {tier.features.map((feat) => (
                  <li key={feat} className="flex items-start gap-2.5 text-sm text-slate-700">
                    <CheckCircle2
                      className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                      aria-hidden="true"
                    />
                    <span>{feat}</span>
                  </li>
                ))}
              </ul>

              <Link
                href="/contact"
                className={`mt-8 inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-3 text-sm font-semibold transition ${
                  tier.highlighted
                    ? "bg-sky-700 text-white hover:bg-sky-800"
                    : "border border-slate-300 bg-white text-slate-900 hover:bg-slate-50"
                }`}
              >
                Request a Quote
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
            </div>
          ))}
        </div>

        {/* Commercial FAQ */}
        <div className="mt-20">
          <div className="flex items-center gap-2">
            <HelpCircle className="h-5 w-5 text-sky-600" aria-hidden="true" />
            <h2 className="text-xl font-bold text-slate-900">Frequently Asked Questions</h2>
          </div>
          <div className="mt-6 grid grid-cols-1 gap-6 md:grid-cols-3">
            {FAQS.map((faq) => (
              <div
                key={faq.q}
                className="rounded-xl border border-slate-200 bg-slate-50/70 p-5"
              >
                <h3 className="text-sm font-semibold text-slate-900">{faq.q}</h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">{faq.a}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <CtaBanner
        title="Need a tailored commercial proposal?"
        description="Tell us about your hotspot sites and router fleet, and we will prepare a clear rollout plan and quote."
      />
    </>
  );
}
