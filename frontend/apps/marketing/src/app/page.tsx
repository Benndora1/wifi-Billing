import {
  AlertOctagon,
  ArrowRight,
  CheckCircle2,
  CreditCard,
  Layers,
  Lock,
  Radio,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Ticket,
  Zap,
} from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";

import { CaptivePortalPreview } from "@/components/CaptivePortalPreview";
import { CtaBanner } from "@/components/CtaBanner";
import { DashboardPreview } from "@/components/DashboardPreview";
import { NetworkOpsPreview } from "@/components/NetworkOpsPreview";
import { WorkflowShowcase } from "@/components/WorkflowShowcase";

export const metadata: Metadata = {
  title: "WiFlow — Multi-Tenant Wi-Fi Billing & ISP Operations Platform",
  description:
    "Automate M-Pesa and Pesapal Wi-Fi checkout, branded captive portals, MikroTik and FreeRADIUS provisioning, financial reconciliation, and NOC alerting in one enterprise ISP platform.",
};

const CORE_FEATURES = [
  {
    icon: CreditCard,
    title: "M-Pesa, Pesapal & Immutable Ledger",
    description:
      "Idempotent Daraja STK Push and Pesapal API 3.0 direct-merchant checkout, authoritative server-side verification, append-only payment records, receipts, and guarded refund tracking.",
  },
  {
    icon: Smartphone,
    title: "Branded Captive Portal",
    description:
      "Mobile-first hotspot sign-in with your ISP branding, server-authoritative package prices, live status polling, and one-time MikroTik credential handoff.",
  },
  {
    icon: Ticket,
    title: "Flexible Packages & Vouchers",
    description:
      "Time-based, data-capped, or unlimited FUP packages with speed policies and printable one-time voucher batches.",
  },
  {
    icon: Radio,
    title: "MikroTik & FreeRADIUS Automation",
    description:
      "Atomic RadCheck/RadReply provisioning, NAS synchronization, encrypted router credentials, and automated CoA session enforcement.",
  },
  {
    icon: RefreshCw,
    title: "Reconciliation & Bounded Recovery",
    description:
      "Detect payment-to-subscription drift, orphaned sessions, and stuck jobs with auditable manual replay approvals.",
  },
  {
    icon: AlertOctagon,
    title: "NOC Incidents & Alerting",
    description:
      "Structured incident lifecycle, maintenance suppression windows, signed webhook and SMTP notifications, and a shared NOC inbox.",
  },
];

const BUSINESS_BENEFITS = [
  {
    icon: Zap,
    title: "Eliminate Manual Activations",
    description:
      "Subscribers pay via M-Pesa or redeem a voucher and get provisioned on your MikroTik routers automatically — day or night.",
  },
  {
    icon: ShieldCheck,
    title: "Prevent Revenue Leakage",
    description:
      "Server-authoritative pricing, append-only payment records, and continuous reconciliation keep billing and active sessions aligned.",
  },
  {
    icon: Layers,
    title: "Scale Across Sites & Teams",
    description:
      "Manage multiple hotspot sites, routers, bandwidth profiles, and staff roles from one clean, permission-aware console.",
  },
  {
    icon: Lock,
    title: "Enterprise Multi-Tenant Isolation",
    description:
      "Every tenant workspace is isolated at the database layer with fail-closed PostgreSQL Row-Level Security and full audit logging.",
  },
];

export default function HomePage() {
  return (
    <>
      {/* Hero Section */}
      <section className="bg-hero-grid relative overflow-hidden bg-[#0b1222] text-white">
        <div className="mx-auto max-w-6xl px-4 pb-20 pt-16 sm:px-6 sm:pt-24 lg:px-8">
          <div className="mx-auto max-w-3xl text-center">
            <span className="inline-flex items-center gap-2 rounded-full border border-sky-400/30 bg-sky-500/10 px-3.5 py-1 text-xs font-semibold text-sky-300">
              Built for Modern Wi-Fi ISPs &amp; Hotspot Operators
            </span>
            <h1 className="mt-6 text-4xl font-bold tracking-tight text-white sm:text-5xl lg:text-6xl">
              Run Your Entire Wi-Fi ISP Business on One Reliable Platform
            </h1>
            <p className="mt-5 text-base leading-relaxed text-slate-300 sm:text-lg">
              WiFlow unifies branded captive portals, automated M-Pesa and Pesapal billing, voucher
              management, MikroTik and FreeRADIUS provisioning, financial reconciliation, and NOC
              alerting — engineered for operational accuracy.
            </p>
            <div className="mt-8 flex flex-col items-center justify-center gap-3 sm:flex-row">
              <Link
                href="/contact"
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-sky-700 px-6 py-3.5 text-sm font-semibold text-white shadow-lg shadow-sky-500/20 transition hover:bg-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0b1222] sm:w-auto"
              >
                Request a Demo
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Link>
              <Link
                href="/demo"
                className="inline-flex w-full items-center justify-center rounded-xl border border-slate-600 bg-slate-900/70 px-6 py-3.5 text-sm font-semibold text-slate-100 transition hover:border-slate-400 hover:bg-slate-800 sm:w-auto"
              >
                Explore Live Demo
              </Link>
            </div>
          </div>

          <div className="mt-14">
            <DashboardPreview />
          </div>
        </div>
      </section>

      {/* Architecture Trust Strip */}
      <section className="border-b border-slate-200 bg-slate-50">
        <div className="mx-auto grid max-w-6xl grid-cols-2 gap-4 px-4 py-6 text-center text-xs font-semibold text-slate-700 sm:px-6 md:grid-cols-4 lg:px-8">
          <div className="rounded-lg bg-white px-3 py-2.5 shadow-2xs ring-1 ring-slate-200/80">
            PostgreSQL FORCE RLS Isolation
          </div>
          <div className="rounded-lg bg-white px-3 py-2.5 shadow-2xs ring-1 ring-slate-200/80">
            M-Pesa Daraja &amp; Pesapal API 3.0
          </div>
          <div className="rounded-lg bg-white px-3 py-2.5 shadow-2xs ring-1 ring-slate-200/80">
            MikroTik RouterOS &amp; FreeRADIUS
          </div>
          <div className="rounded-lg bg-white px-3 py-2.5 shadow-2xs ring-1 ring-slate-200/80">
            Built-In Reconciliation &amp; NOC
          </div>
        </div>
      </section>

      {/* Interactive Subscriber-to-Connect Workflow */}
      <section className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:px-8">
        <div className="mx-auto max-w-2xl text-center">
          <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
            End-to-End Automation
          </p>
          <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
            From Hotspot Sign-In to Verified Connection
          </h2>
          <p className="mt-3 text-sm leading-relaxed text-slate-600 sm:text-base">
            Every step from package selection to MikroTik login is coordinated by authoritative
            backend verification — with zero manual intervention.
          </p>
        </div>

        <div className="mt-10">
          <WorkflowShowcase />
        </div>
      </section>

      {/* Platform Features Grid */}
      <section className="border-y border-slate-200/80 bg-slate-50 py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="flex flex-col items-start justify-between gap-4 sm:flex-row sm:items-end">
            <div className="max-w-2xl">
              <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
                Platform Capabilities
              </p>
              <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
                Everything Needed to Operate a Reliable ISP
              </h2>
            </div>
            <Link
              href="/features"
              className="inline-flex items-center gap-1.5 text-sm font-semibold text-sky-700 hover:text-sky-800"
            >
              View all features
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          </div>

          <div className="mt-10 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
            {CORE_FEATURES.map((feature) => {
              const Icon = feature.icon;
              return (
                <div
                  key={feature.title}
                  className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs transition hover:border-sky-200 hover:shadow-md"
                >
                  <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-sky-50 text-sky-600">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </span>
                  <h3 className="mt-4 text-base font-semibold text-slate-900">{feature.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">
                    {feature.description}
                  </p>
                </div>
              );
            })}
          </div>
        </div>
      </section>

      {/* Network Operations + Captive Portal Previews */}
      <section className="mx-auto max-w-6xl px-4 py-20 sm:px-6 lg:px-8">
        <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <NetworkOpsPreview />
          </div>
          <div className="lg:col-span-5">
            <div className="mb-5 text-center lg:text-left">
              <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
                Subscriber Experience
              </p>
              <h2 className="mt-1.5 text-2xl font-bold tracking-tight text-slate-900">
                Mobile-First Branded Captive Portal
              </h2>
              <p className="mt-2 text-sm text-slate-600">
                Customize with your brand name, colors, logo, and support contacts. Toggle between
                M-Pesa and voucher flows below.
              </p>
            </div>
            <CaptivePortalPreview />
          </div>
        </div>
      </section>

      {/* Business Benefits */}
      <section className="border-t border-slate-200/80 bg-slate-50 py-20">
        <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-2xl text-center">
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              Why Operators Choose WiFlow
            </p>
            <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
              Engineered for Financial Accuracy &amp; Operational Calm
            </h2>
          </div>

          <div className="mt-12 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
            {BUSINESS_BENEFITS.map((benefit) => {
              const Icon = benefit.icon;
              return (
                <div
                  key={benefit.title}
                  className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xs"
                >
                  <Icon className="h-6 w-6 text-sky-600" aria-hidden="true" />
                  <h3 className="mt-4 text-base font-semibold text-slate-900">{benefit.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-slate-600">
                    {benefit.description}
                  </p>
                </div>
              );
            })}
          </div>

          <div className="mt-10 flex flex-wrap items-center justify-center gap-x-8 gap-y-2 text-xs font-medium text-slate-600">
            <span className="inline-flex items-center gap-1.5">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
              Role-Based Access Control (RBAC)
            </span>
            <span className="inline-flex items-center gap-1.5">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
              Encrypted Gateway &amp; Router Credentials
            </span>
            <span className="inline-flex items-center gap-1.5">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />
              Audit Logs on Sensitive Operations
            </span>
          </div>
        </div>
      </section>

      <CtaBanner />
    </>
  );
}
