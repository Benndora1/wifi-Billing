"use client";

import { CheckCircle2, CreditCard, Radio, Smartphone, Wifi } from "lucide-react";
import { useState } from "react";

const WORKFLOW_STEPS = [
  {
    id: "select",
    step: "01",
    title: "Subscriber Selects a Package",
    shortLabel: "1. Select Plan",
    icon: Smartphone,
    summary:
      "Your customer connects to your Wi-Fi hotspot and lands on your tenant-branded captive portal with server-authoritative package prices.",
    guarantees: [
      "Operator branding, logo, colors, and support details",
      "Server-authoritative pricing — never trusting client amounts",
      "Supports M-Pesa, Pesapal hosted checkout, and prepaid voucher redemption",
    ],
  },
  {
    id: "pay",
    step: "02",
    title: "Idempotent M-Pesa STK Push & Pesapal Checkout",
    shortLabel: "2. M-Pesa Pay",
    icon: CreditCard,
    summary:
      "The customer pays via M-Pesa STK Push or Pesapal API 3.0 hosted checkout. WiFlow verifies payment status authoritatively server-side and protects against duplicate prompts or forged returns.",
    guarantees: [
      "Idempotent initiation prevents accidental double charges",
      "Server-verified settlement — browser returns never unlock access",
      "Immutable append-only payment ledger and reconciliation routing",
    ],
  },
  {
    id: "provision",
    step: "03",
    title: "Authoritative RADIUS Provisioning",
    shortLabel: "3. Provision",
    icon: Radio,
    summary:
      "Once Daraja or Pesapal payment settlement is verified server-side, WiFlow activates the subscription and provisions FreeRADIUS credentials with MikroTik speed and validity policies.",
    guarantees: [
      "Credentials are issued only after verified payment and RADIUS success",
      "MikroTik rate limits and session timeouts enforced automatically",
      "Separate status-polling and one-time credential-claim tokens",
    ],
  },
  {
    id: "connect",
    step: "04",
    title: "Instant MikroTik Hotspot Login",
    shortLabel: "4. Connect",
    icon: Wifi,
    summary:
      "The captive portal claims ephemeral credentials and hands them straight to the local MikroTik router login endpoint — getting the customer online in seconds.",
    guarantees: [
      "Strict local/allowlisted MikroTik login URL validation",
      "Bounded lost-response recovery if mobile signal drops mid-handoff",
      "Automatic session accounting and expiry enforcement via CoA",
    ],
  },
] as const;

export function WorkflowShowcase() {
  const [activeIndex, setActiveIndex] = useState(0);
  const current = WORKFLOW_STEPS[activeIndex];
  const CurrentIcon = current.icon;

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:p-8">
      <div
        role="tablist"
        aria-label="Subscriber to connection workflow"
        className="grid grid-cols-2 gap-2 sm:grid-cols-4"
        onKeyDown={(e) => {
          if (e.key === "ArrowRight") {
            e.preventDefault();
            const nextIdx = (activeIndex + 1) % WORKFLOW_STEPS.length;
            setActiveIndex(nextIdx);
            document.getElementById(`workflow-tab-${WORKFLOW_STEPS[nextIdx].id}`)?.focus();
          } else if (e.key === "ArrowLeft") {
            e.preventDefault();
            const nextIdx = (activeIndex - 1 + WORKFLOW_STEPS.length) % WORKFLOW_STEPS.length;
            setActiveIndex(nextIdx);
            document.getElementById(`workflow-tab-${WORKFLOW_STEPS[nextIdx].id}`)?.focus();
          }
        }}
      >
        {WORKFLOW_STEPS.map((item, idx) => {
          const active = idx === activeIndex;
          return (
            <button
              key={item.id}
              id={`workflow-tab-${item.id}`}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls="workflow-tabpanel"
              onClick={() => setActiveIndex(idx)}
              className={`flex min-h-[44px] items-center justify-center gap-2 rounded-xl border px-3 py-3 text-xs font-semibold transition sm:text-sm ${
                active
                  ? "border-sky-600 bg-sky-50 text-sky-800 shadow-xs"
                  : "border-slate-200 bg-slate-50/70 text-slate-600 hover:border-slate-300 hover:bg-white hover:text-slate-900"
              }`}
            >
              <span>{item.shortLabel}</span>
            </button>
          );
        })}
      </div>

      <div
        id="workflow-tabpanel"
        role="tabpanel"
        aria-labelledby={`workflow-tab-${current.id}`}
        className="mt-6 grid grid-cols-1 items-start gap-6 rounded-xl border border-slate-100 bg-slate-50/80 p-6 md:grid-cols-12"
      >
        <div className="md:col-span-7">
          <div className="flex items-center gap-3">
            <span className="flex h-11 w-11 items-center justify-center rounded-xl bg-sky-600 text-white shadow-xs">
              <CurrentIcon className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <p className="font-mono text-xs font-semibold text-sky-700">STEP {current.step}</p>
              <h3 className="text-lg font-semibold text-slate-900">{current.title}</h3>
            </div>
          </div>
          <p className="mt-4 text-sm leading-relaxed text-slate-600">{current.summary}</p>
        </div>

        <div className="md:col-span-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
            Built-In Engineering Guarantees
          </p>
          <ul className="mt-3 space-y-2.5">
            {current.guarantees.map((guarantee) => (
              <li key={guarantee} className="flex items-start gap-2.5 text-sm text-slate-700">
                <CheckCircle2
                  className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600"
                  aria-hidden="true"
                />
                <span>{guarantee}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
