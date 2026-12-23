import { ArrowRight, CheckCircle2, ExternalLink, LayoutDashboard, Smartphone } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { CaptivePortalPreview } from "@/components/CaptivePortalPreview";
import { DashboardPreview } from "@/components/DashboardPreview";

export const metadata: Metadata = {
  title: "Live Demo",
  description:
    "Explore the WiFlow ISP Operations Console and Branded Customer Captive Portal experience, or schedule a guided walkthrough for your network.",
};

const DEMO_SCENARIOS = [
  "Create internet packages, bandwidth profiles, and printable voucher batches.",
  "Experience the branded customer captive portal for voucher redemption and M-Pesa checkout.",
  "Inspect the immutable payment ledger, allocations, and guarded refund workflows.",
  "Monitor MikroTik router fleet status, FreeRADIUS sessions, and CoA enforcement.",
  "Review reconciliation findings, bounded recovery sweeps, and NOC incident alerts.",
];

export default function DemoPage() {
  const dashboardUrl = process.env.NEXT_PUBLIC_DASHBOARD_URL || null;
  const portalUrl = process.env.NEXT_PUBLIC_PORTAL_URL || null;

  return (
    <>
      <section className="bg-[#0b1222] py-16 text-white sm:py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="max-w-3xl">
            <span className="inline-flex rounded-full border border-sky-400/30 bg-sky-500/10 px-3 py-1 text-xs font-semibold text-sky-300">
              Interactive Product Tour
            </span>
            <h1 className="mt-4 text-3xl font-bold tracking-tight sm:text-5xl">
              Experience Both Sides of WiFlow
            </h1>
            <p className="mt-4 text-base leading-relaxed text-slate-300">
              Preview the ISP Operations Console your team runs every day alongside the mobile-first
              Captive Portal your subscribers use to pay and connect.
            </p>
            <div className="mt-7 flex flex-wrap gap-3">
              <Link
                href="/demo/workspace"
                className="inline-flex items-center gap-2 rounded-xl bg-sky-700 px-6 py-3 text-sm font-semibold text-white shadow-lg shadow-sky-500/20 transition hover:bg-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0b1222]"
              >
                Launch Interactive 6-Step Demo
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link
                href="/contact"
                className="inline-flex items-center rounded-xl border border-slate-600 bg-slate-900/70 px-5 py-3 text-sm font-semibold text-slate-100 transition hover:border-slate-400 hover:bg-slate-800"
              >
                Book Guided Walkthrough
              </Link>
            </div>
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-2">
          {/* ISP Operations Console Card */}
          <div className="flex flex-col rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex items-center gap-3">
              <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-sky-50 text-sky-600">
                <LayoutDashboard className="h-5 w-5" aria-hidden="true" />
              </span>
              <div>
                <h2 className="text-lg font-bold text-slate-900">ISP Operations Console</h2>
                <p className="text-xs text-slate-500">
                  For ISP owners, finance teams, support agents &amp; network engineers
                </p>
              </div>
            </div>
            <p className="mt-4 text-sm leading-relaxed text-slate-600">
              Manage customers, packages, vouchers, subscriptions, M-Pesa payments, MikroTik
              routers, reconciliation findings, and NOC incidents from one RBAC-secured workspace.
            </p>
            <div className="mt-6 flex-1">
              <DashboardPreview compact />
            </div>
            <div className="mt-6 flex flex-wrap gap-3">
              {dashboardUrl ? (
                <a
                  href={dashboardUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-2 rounded-xl bg-sky-700 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-sky-800"
                >
                  Open Demo Console
                  <ExternalLink className="h-4 w-4" aria-hidden="true" />
                </a>
              ) : (
                <>
                  <Link
                    href="/demo/workspace"
                    className="inline-flex items-center gap-2 rounded-xl bg-sky-700 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-sky-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
                  >
                    Launch Interactive Console Demo
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                  <Link
                    href="/contact"
                    className="inline-flex items-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800 transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
                  >
                    Request Guided Access
                  </Link>
                </>
              )}
            </div>
          </div>

          {/* Captive Portal Card */}
          <div className="flex flex-col rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex items-center gap-3">
              <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-sky-50 text-sky-600">
                <Smartphone className="h-5 w-5" aria-hidden="true" />
              </span>
              <div>
                <h2 className="text-lg font-bold text-slate-900">Customer Captive Portal</h2>
                <p className="text-xs text-slate-500">
                  Mobile-first hotspot sign-in branded for your ISP
                </p>
              </div>
            </div>
            <p className="mt-4 text-sm leading-relaxed text-slate-600">
              Try toggling between M-Pesa STK Push and prepaid voucher redemption in the
              illustrative preview below, or request a live walkthrough connected to a sandbox
              environment.
            </p>
            <div className="mt-6 flex flex-1 items-center justify-center">
              <CaptivePortalPreview />
            </div>
            <div className="mt-6 flex flex-wrap gap-3">
              {portalUrl ? (
                <a
                  href={portalUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-5 py-2.5 text-sm font-semibold text-slate-900 transition hover:bg-slate-50"
                >
                  Open Captive Portal Preview
                  <ExternalLink className="h-4 w-4" aria-hidden="true" />
                </a>
              ) : (
                <>
                  <Link
                    href="/demo/workspace"
                    className="inline-flex items-center gap-2 rounded-xl bg-sky-700 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-sky-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
                  >
                    Try Captive Portal in Live Demo
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Link>
                  <Link
                    href="/contact"
                    className="inline-flex items-center rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-800 transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
                  >
                    Book Live Walkthrough
                  </Link>
                </>
              )}
            </div>
          </div>
        </div>

        {/* Guided Walkthrough Checklist */}
        <div className="mt-12 rounded-2xl border border-slate-200 bg-slate-50 p-6 sm:p-8">
          <h2 className="text-lg font-bold text-slate-900">
            What We Cover in a Guided Product Walkthrough
          </h2>
          <ul className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2">
            {DEMO_SCENARIOS.map((item) => (
              <li key={item} className="flex items-start gap-2.5 text-sm text-slate-700">
                <CheckCircle2
                  className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                  aria-hidden="true"
                />
                <span>{item}</span>
              </li>
            ))}
          </ul>
          <p className="mt-5 text-xs text-slate-500">
            Note: Live demonstrations run in an isolated synthetic tenant workspace separate from
            production ISP data.
          </p>
        </div>
      </section>
    </>
  );
}
