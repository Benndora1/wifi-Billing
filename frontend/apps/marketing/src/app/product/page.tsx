import { ArrowRight, Database, Layers, Radio, ShieldCheck, Smartphone, Users } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { CtaBanner } from "@/components/CtaBanner";
import { DashboardPreview } from "@/components/DashboardPreview";

export const metadata: Metadata = {
  title: "Product Overview",
  description:
    "Discover how WiFlow connects subscriber captive portals, M-Pesa billing, MikroTik and FreeRADIUS provisioning, and NOC monitoring in one multi-tenant architecture.",
};

const ARCHITECTURE_PILLARS = [
  {
    icon: Smartphone,
    title: "1. Subscriber Acquisition Layer",
    description:
      "Tenant-branded captive portals present active internet packages with server-authoritative prices, supporting both M-Pesa STK Push checkout and one-time voucher redemption.",
  },
  {
    icon: ShieldCheck,
    title: "2. Financial & Billing Core",
    description:
      "Advisory-lock idempotency prevents duplicate STK prompts. Verified settlements append to an immutable payment ledger with allocations, receipts, and structured refund workflows.",
  },
  {
    icon: Radio,
    title: "3. Network & RADIUS Provisioning",
    description:
      "Confirmed payments trigger transactional outbox provisioning into FreeRADIUS (RadCheck/RadReply) and MikroTik rate/session policies, with CoA disconnect enforcement on expiry or suspension.",
  },
  {
    icon: Database,
    title: "4. Multi-Tenant Isolation & NOC",
    description:
      "Fail-closed PostgreSQL Row-Level Security isolates every ISP tenant. Fleet health checks, reconciliation sweeps, and SLA-escalated NOC alerts keep operators in control.",
  },
];

export default function ProductPage() {
  return (
    <>
      <section className="bg-[#0b1222] py-16 text-white sm:py-24">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl">
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-400">
              Product Overview
            </p>
            <h1 className="mt-3 text-3xl font-bold tracking-tight sm:text-5xl">
              One Operational Backbone for Your Entire ISP Business
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-300">
              Instead of stitching together fragile scripts, spreadsheets, and disconnected billing
              tools, WiFlow brings subscriber portals, mobile-money settlement, RADIUS provisioning,
              and network operations into one cohesive platform.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link
                href="/demo"
                className="inline-flex items-center gap-2 rounded-xl bg-sky-700 px-5 py-3 text-sm font-semibold text-white transition hover:bg-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0b1222]"
              >
                Explore Live Demo
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link
                href="/features"
                className="inline-flex items-center rounded-xl border border-slate-600 px-5 py-3 text-sm font-semibold text-slate-100 transition hover:bg-slate-800"
              >
                Explore Features
              </Link>
            </div>
          </div>

          <div className="mt-12">
            <DashboardPreview />
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:px-8">
        <div className="max-w-2xl">
          <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
            Platform Architecture
          </p>
          <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-900">
            Four Tightly Integrated Operational Layers
          </h2>
        </div>

        <div className="mt-10 grid grid-cols-1 gap-6 md:grid-cols-2">
          {ARCHITECTURE_PILLARS.map((pillar) => {
            const Icon = pillar.icon;
            return (
              <div
                key={pillar.title}
                className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs"
              >
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-sky-50 text-sky-600">
                  <Icon className="h-5 w-5" aria-hidden="true" />
                </span>
                <h3 className="mt-4 text-lg font-semibold text-slate-900">{pillar.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-600">{pillar.description}</p>
              </div>
            );
          })}
        </div>

        <div className="mt-12 grid grid-cols-1 gap-6 rounded-2xl border border-slate-200 bg-slate-50 p-6 sm:grid-cols-2 sm:p-8">
          <div className="flex items-start gap-3">
            <Users className="mt-1 h-5 w-5 shrink-0 text-sky-600" aria-hidden="true" />
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Granular Staff Permissions</h3>
              <p className="mt-1 text-sm text-slate-600">
                Separate customer support, finance reconciliation, network engineering, and tenant
                admin roles with permission-gated UI and API endpoints.
              </p>
            </div>
          </div>
          <div className="flex items-start gap-3">
            <Layers className="mt-1 h-5 w-5 shrink-0 text-sky-600" aria-hidden="true" />
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Built for Multi-Site Growth</h3>
              <p className="mt-1 text-sm text-slate-600">
                Organize routers by network site, standardize bandwidth profiles across packages,
                and monitor fleet health from a single executive overview.
              </p>
            </div>
          </div>
        </div>
      </section>

      <CtaBanner />
    </>
  );
}
