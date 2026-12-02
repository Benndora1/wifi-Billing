"use client";

import { Building2, CheckCircle2, GraduationCap, Radio, Wifi } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

const SOLUTIONS = [
  {
    id: "hotspots",
    label: "Hotspot Operators",
    icon: Wifi,
    headline: "Turn High-Footfall Locations into Self-Service Wi-Fi Revenue",
    summary:
      "Ideal for commercial centers, transit hubs, cafés, and neighborhood hotspots selling hourly, daily, or weekly Wi-Fi passes.",
    challenges: [
      "Customers abandoning slow or manual M-Pesa confirmation processes",
      "Duplicate voucher sharing and untracked cash resellers",
      "Support calls when payments succeed but hotspot login fails",
    ],
    capabilities: [
      "Branded mobile-first captive portal with M-Pesa STK Push and voucher redemption",
      "One-time credential claiming with bounded lost-response recovery",
      "Printable voucher batches with instant revocation and usage tracking",
      "Automatic session expiry and MikroTik speed enforcement via FreeRADIUS",
    ],
  },
  {
    id: "estates",
    label: "Estates & Apartments",
    icon: Building2,
    headline: "Deliver Predictable Home & Apartment Wi-Fi Billing",
    summary:
      "Built for residential ISPs and property operators managing recurring subscribers, multi-device households, and guest access.",
    challenges: [
      "Manually disconnecting overdue accounts across multiple estate routers",
      "Tracking partial payments, overpayments, and customer credits",
      "Separating registered residents from short-term guest passes",
    ],
    capabilities: [
      "Registered customer directory separate from guest captive-portal purchases",
      "Recurring and fixed-validity subscriptions with automated CoA enforcement",
      "Immutable payment ledger with allocation tracking and guarded refunds",
      "Per-site router monitoring so technicians spot outages before residents call",
    ],
  },
  {
    id: "campuses",
    label: "Campuses & Institutions",
    icon: GraduationCap,
    headline: "Manage High-Density Student & Visitor Wi-Fi with Policy Control",
    summary:
      "Designed for hostels, colleges, and hospitality campuses requiring fair usage policies, concurrent device caps, and voucher distribution.",
    challenges: [
      "Bandwidth congestion from unconstrained heavy downloads",
      "High onboarding volume at the start of every term",
      "Auditability for institutional IT and finance teams",
    ],
    capabilities: [
      "Reusable bandwidth profiles with Fair Usage Policy (FUP) and concurrent session limits",
      "Bulk voucher batch creation for campus shops and student onboarding",
      "Role-based access control separating finance, support, and network engineers",
      "RADIUS session accounting and anomaly visibility",
    ],
  },
  {
    id: "regional",
    label: "Regional Multi-Site ISPs",
    icon: Radio,
    headline: "Operate Multiple Sites and Router Fleets from One NOC",
    summary:
      "Engineered for growing ISPs managing distributed MikroTik infrastructure, regional teams, and high payment volumes.",
    challenges: [
      "Fragmented visibility across distributed router sites and gateways",
      "Silent drift between M-Pesa receipts and active RADIUS subscriptions",
      "Alert fatigue during scheduled tower or fiber maintenance",
    ],
    capabilities: [
      "Multi-site router fleet monitoring with CPU, memory, and latency pressure indicators",
      "Automated reconciliation runs and bounded recovery with approval workflows",
      "Structured NOC incident lifecycle with scoped maintenance suppression windows",
      "Signed webhook, SMTP email, and shared in-app NOC alerting",
    ],
  },
] as const;

export function SolutionsTabs() {
  const [selectedId, setSelectedId] = useState<(typeof SOLUTIONS)[number]["id"]>("hotspots");
  const current = SOLUTIONS.find((s) => s.id === selectedId) ?? SOLUTIONS[0];
  const Icon = current.icon;

  return (
    <div>
      <div
        role="tablist"
        aria-label="ISP solution segments"
        className="grid grid-cols-2 gap-2 sm:grid-cols-4"
        onKeyDown={(e) => {
          const idx = SOLUTIONS.findIndex((s) => s.id === current.id);
          if (e.key === "ArrowRight") {
            e.preventDefault();
            const nextId = SOLUTIONS[(idx + 1) % SOLUTIONS.length].id;
            setSelectedId(nextId);
            document.getElementById(`solutions-tab-${nextId}`)?.focus();
          } else if (e.key === "ArrowLeft") {
            e.preventDefault();
            const nextId = SOLUTIONS[(idx - 1 + SOLUTIONS.length) % SOLUTIONS.length].id;
            setSelectedId(nextId);
            document.getElementById(`solutions-tab-${nextId}`)?.focus();
          }
        }}
      >
        {SOLUTIONS.map((sol) => {
          const active = sol.id === current.id;
          const TabIcon = sol.icon;
          return (
            <button
              key={sol.id}
              id={`solutions-tab-${sol.id}`}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls="solutions-tabpanel"
              onClick={() => setSelectedId(sol.id)}
              className={`flex min-h-[44px] items-center justify-center gap-2 rounded-xl border px-3 py-3 text-xs font-semibold transition sm:text-sm ${
                active
                  ? "border-sky-600 bg-sky-50 text-sky-800 shadow-xs"
                  : "border-slate-200 bg-white text-slate-600 hover:border-slate-300 hover:text-slate-900"
              }`}
            >
              <TabIcon className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{sol.label}</span>
            </button>
          );
        })}
      </div>

      <div
        id="solutions-tabpanel"
        role="tabpanel"
        aria-labelledby={`solutions-tab-${current.id}`}
        className="mt-8 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8"
      >
        <div className="flex items-start gap-4">
          <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-sky-600 text-white">
            <Icon className="h-6 w-6" aria-hidden="true" />
          </span>
          <div>
            <h2 className="text-xl font-bold text-slate-900 sm:text-2xl">{current.headline}</h2>
            <p className="mt-2 text-sm leading-relaxed text-slate-600">{current.summary}</p>
          </div>
        </div>

        <div className="mt-8 grid grid-cols-1 gap-6 md:grid-cols-2">
          <div className="rounded-xl border border-slate-100 bg-slate-50 p-5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Common Operational Challenges
            </h3>
            <ul className="mt-3 space-y-2.5 text-sm text-slate-700">
              {current.challenges.map((item) => (
                <li key={item} className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>

          <div className="rounded-xl border border-sky-100 bg-sky-50/50 p-5">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              How WiFlow Solves It
            </h3>
            <ul className="mt-3 space-y-2.5 text-sm text-slate-800">
              {current.capabilities.map((item) => (
                <li key={item} className="flex items-start gap-2.5">
                  <CheckCircle2
                    className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                    aria-hidden="true"
                  />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="mt-8 flex flex-wrap items-center justify-between gap-4 border-t border-slate-100 pt-6">
          <p className="text-sm text-slate-600">
            Want to see how WiFlow fits your{" "}
            {current.id === "regional" ? "regional multi-site ISP" : current.label.toLowerCase()}{" "}
            deployment?
          </p>
          <Link
            href="/contact"
            className="rounded-xl bg-sky-700 px-5 py-2.5 text-sm font-semibold text-white transition hover:bg-sky-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
          >
            Request a Tailored Demo
          </Link>
        </div>
      </div>
    </div>
  );
}
