import { Database, KeyRound, Lock, ShieldCheck } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Security & Tenant Isolation",
  description:
    "How WiFlow isolates ISP tenant data, protects payment gateways and credentials, and enforces server-authoritative billing.",
};

const SECURITY_PILLARS = [
  {
    icon: Database,
    title: "Fail-Closed PostgreSQL Row-Level Security",
    description:
      "Every tenant-scoped table enforces PostgreSQL FORCE ROW LEVEL SECURITY so queries execute strictly within the authenticated ISP tenant boundary.",
  },
  {
    icon: KeyRound,
    title: "HttpOnly Sessions, CSRF & Role-Based Access",
    description:
      "Dashboard sessions use HttpOnly cookies, rotating refresh tokens, CSRF validation, and granular RBAC permissions separating platform administrators from ISP roles.",
  },
  {
    icon: Lock,
    title: "Encrypted Gateway & Router Secrets",
    description:
      "M-Pesa Daraja keys, Pesapal consumer credentials, and MikroTik router secrets are encrypted at rest with AES-256-GCM and treated as write-only in the UI.",
  },
  {
    icon: ShieldCheck,
    title: "Server-Authoritative Payment & Handoff Controls",
    description:
      "Captive portal pricing, payment settlement verification, Pesapal redirect allowlists (HTTPS port 443), and local MikroTik login URL checks are enforced before credentials are released.",
  },
];

export default function SecurityPage() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-16 sm:px-6 lg:px-8">
      <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
        Architecture &amp; Trust
      </p>
      <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
        Security &amp; Multi-Tenant Isolation
      </h1>
      <p className="mt-4 text-base leading-relaxed text-slate-600">
        WiFlow is engineered from the database layer up to isolate ISP tenants, protect subscriber
        payments, and prevent unauthorized credential exposure.
      </p>

      <div className="mt-10 grid grid-cols-1 gap-6 sm:grid-cols-2">
        {SECURITY_PILLARS.map((item) => {
          const Icon = item.icon;
          return (
            <section
              key={item.title}
              className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs"
            >
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-sky-50 text-sky-700">
                <Icon className="h-5 w-5" aria-hidden="true" />
              </span>
              <h2 className="mt-4 text-base font-semibold text-slate-900">{item.title}</h2>
              <p className="mt-2 text-sm leading-relaxed text-slate-600">{item.description}</p>
            </section>
          );
        })}
      </div>

      <section className="mt-10 rounded-2xl border border-slate-200 bg-slate-50 p-6">
        <h2 className="text-base font-semibold text-slate-900">
          Direct-Merchant Payment Settlement Boundary
        </h2>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          Each ISP configures its own M-Pesa Daraja and Pesapal API 3.0 merchant credentials.
          WiFlow never trusts browser return parameters as proof of payment and never reveals
          hotspot access credentials until authoritative backend confirmation and RADIUS
          provisioning succeed.
        </p>
        <div className="mt-5 flex flex-wrap gap-3">
          <Link
            href="/demo/workspace"
            className="inline-flex min-h-[44px] items-center rounded-xl bg-sky-700 px-4 py-2 text-sm font-semibold text-white hover:bg-sky-800"
          >
            Explore Interactive Demo
          </Link>
          <Link
            href="/contact"
            className="inline-flex min-h-[44px] items-center rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-100"
          >
            Contact Engineering
          </Link>
        </div>
      </section>
    </div>
  );
}
