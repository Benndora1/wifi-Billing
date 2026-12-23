import {
  AlertOctagon,
  CheckCircle2,
  CreditCard,
  Lock,
  Radio,
  RefreshCw,
  Smartphone,
  Ticket,
} from "lucide-react";
import type { Metadata } from "next";

import { CtaBanner } from "@/components/CtaBanner";

export const metadata: Metadata = {
  title: "Features",
  description:
    "Explore WiFlow capabilities across M-Pesa billing, prepaid vouchers, branded captive portals, MikroTik and FreeRADIUS provisioning, reconciliation, and NOC alerting.",
};

const FEATURE_GROUPS = [
  {
    icon: CreditCard,
    category: "Billing & M-Pesa Integration",
    summary: "Financial-grade payment tracking designed for mobile-money ISP operations.",
    items: [
      "Safaricom Daraja M-Pesa STK Push initiation with encrypted per-tenant gateway credentials",
      "Advisory-lock idempotency preventing duplicate STK prompts and double charges",
      "Ambiguous provider outcome classification routed safely to reconciliation",
      "Immutable append-only payment ledger, payment allocations, and receipt records",
      "Full, partial, and provider-reversal refund workflows with subscription impact handling",
    ],
  },
  {
    icon: Ticket,
    category: "Packages, Speed Policies & Vouchers",
    summary: "Design commercial Wi-Fi plans that match how your customers buy access.",
    items: [
      "Time-based, data-capped, recurring, and unlimited Fair Usage Policy (FUP) packages",
      "Reusable bandwidth profiles (download/upload speeds, burst limits, priority)",
      "Immutable package snapshots locking purchased terms even when catalog prices change",
      "Printable voucher batch generation with one-time code disclosure and instant revocation",
      "Concurrent device session limits per package",
    ],
  },
  {
    icon: Smartphone,
    category: "Customer Captive Portal",
    summary: "A fast, trustworthy mobile checkout experience branded for your ISP.",
    items: [
      "Per-tenant branding: logo, brand colors, welcome message, and support contacts",
      "Server-authoritative pricing — client payloads can never tamper with package prices",
      "Real-time payment and provisioning progress tracking without exposing credentials",
      "Separate status-polling and one-time credential-claim tokens with bounded recovery",
      "Validated MikroTik link-login-only handoff protecting against unsafe redirect targets",
    ],
  },
  {
    icon: Radio,
    category: "MikroTik & FreeRADIUS Automation",
    summary: "Direct network enforcement without manual WinBox edits.",
    items: [
      "Automated FreeRADIUS RadCheck and RadReply provisioning per subscription",
      "MikroTik RouterOS fleet inventory, NAS synchronization, and encrypted credential rotation",
      "Site-level health monitoring tracking CPU, memory, latency, and stale health checks",
      "RADIUS accounting session tracking and anomaly detection",
      "CoA (Change of Authorization) disconnect enforcement with management CIDR allowlisting",
    ],
  },
  {
    icon: RefreshCw,
    category: "Reconciliation & Operational Recovery",
    summary: "Catch and resolve billing or provisioning drift before customers call support.",
    items: [
      "On-demand reconciliation runs detecting payment, subscription, and session discrepancies",
      "Severity-classified findings with evidence payloads and structured resolution workflows",
      "Guarded recovery operations with replay-generation caps and operator approval controls",
      "Transactional outbox visibility for full traceability from payment to activation",
    ],
  },
  {
    icon: AlertOctagon,
    category: "Incidents, NOC Alerting & Security",
    summary: "Keep engineering and support teams aligned during network or gateway events.",
    items: [
      "Structured incident lifecycle: Open, Acknowledged, Investigating, Suppressed, Resolved, Closed",
      "Scoped maintenance suppression windows preventing alert fatigue during planned work",
      "Write-only encrypted webhook (HMAC-signed) and SMTP email alert channels with storm suppression",
      "Shared in-app NOC notification inbox with unread indicators",
      "Fail-closed PostgreSQL Row-Level Security (FORCE RLS) and full audit trails",
    ],
  },
];

export default function FeaturesPage() {
  return (
    <>
      <section className="border-b border-slate-200 bg-slate-50 py-16 sm:py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              Capabilities
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-5xl">
              Purpose-Built Features for Modern Wi-Fi ISPs
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-600">
              Every module in WiFlow is built around real ISP workflows — from M-Pesa checkout and
              MikroTik provisioning to financial reconciliation and NOC incident response.
            </p>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-8 md:grid-cols-2">
          {FEATURE_GROUPS.map((group) => {
            const Icon = group.icon;
            return (
              <div
                key={group.category}
                className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs sm:p-7"
              >
                <div className="flex items-center gap-3">
                  <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-sky-50 text-sky-600">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </span>
                  <h2 className="text-lg font-semibold text-slate-900">{group.category}</h2>
                </div>
                <p className="mt-3 text-sm text-slate-600">{group.summary}</p>
                <ul className="mt-5 space-y-2.5 border-t border-slate-100 pt-5">
                  {group.items.map((item) => (
                    <li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
                      <CheckCircle2
                        className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                        aria-hidden="true"
                      />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
        </div>

        <div className="mt-12 flex items-start gap-3 rounded-2xl border border-slate-200 bg-slate-50 p-6">
          <Lock className="mt-0.5 h-5 w-5 shrink-0 text-sky-600" aria-hidden="true" />
          <p className="text-sm leading-relaxed text-slate-700">
            <span className="font-semibold text-slate-900">Security by Architecture:</span>{" "}
            Gateway secrets, router credentials, and alert signing keys are encrypted at rest with
            AES-256-GCM and never returned in plaintext after creation.
          </p>
        </div>
      </section>

      <CtaBanner />
    </>
  );
}
