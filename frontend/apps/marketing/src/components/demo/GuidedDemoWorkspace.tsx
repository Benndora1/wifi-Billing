"use client";

import {
  AlertOctagon,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  CheckCircle2,
  CreditCard,
  LayoutGrid,
  Package,
  Plus,
  Radio,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Ticket,
  Users,
  Wifi,
} from "lucide-react";
import Link from "next/link";
import { useState, useSyncExternalStore } from "react";

import { BusinessIntelligenceView } from "@/components/demo/analytics/BusinessIntelligenceView";
import { MpesaCheckoutSimulator } from "@/components/demo/MpesaCheckoutSimulator";
import { selectWorkspaceKpis } from "@/lib/demo-analytics";

import {
  DEMO_STEPS,
  getDemoClientSnapshot,
  getDemoServerSnapshot,
  resetDemoState,
  subscribeDemoState,
  updateDemoState,
  type DemoWorkspaceState,
} from "@/lib/demo-store";

export function GuidedDemoWorkspace() {
  const state = useSyncExternalStore(
    subscribeDemoState,
    getDemoClientSnapshot,
    getDemoServerSnapshot,
  );
  const [announcement, setAnnouncement] = useState<string | null>(null);
  const [workspaceMode, setWorkspaceMode] = useState<"guided" | "bi">("guided");
  const [showModeTooltip, setShowModeTooltip] = useState(false);

  // Step 2: New package form
  const [newPkgName, setNewPkgName] = useState("");
  const [newPkgPrice, setNewPkgPrice] = useState("250");
  const [newPkgValidity, setNewPkgValidity] = useState("48 hrs");
  const [newPkgSpeed, setNewPkgSpeed] = useState("20 Mbps down / 10 Mbps up");

  // Step 3: New voucher batch form
  const [batchPkgName, setBatchPkgName] = useState("24 Hour Unlimited");
  const [batchPrefix, setBatchPrefix] = useState("SN-VIP");
  const [batchQty, setBatchQty] = useState("3");

  // Step 4: Portal voucher redemption preview
  const [portalCode, setPortalCode] = useState("");
  const [portalResult, setPortalResult] = useState<{ ok: boolean; text: string } | null>(null);

  function updateState(updater: (prev: DemoWorkspaceState) => DemoWorkspaceState, notice?: string) {
    updateDemoState(updater);
    if (notice) setAnnouncement(notice);
  }

  function handleReset() {
    resetDemoState();
    setPortalCode("");
    setPortalResult(null);
    setAnnouncement("Demo workspace reset to initial synthetic seed state.");
  }

  function handleCreatePackage(event: React.FormEvent) {
    event.preventDefault();
    const cleanName = newPkgName.trim();
    const parsedPrice = Number(newPkgPrice);
    if (!cleanName || Number.isNaN(parsedPrice) || parsedPrice <= 0) return;

    updateState(
      (prev) => ({
        ...prev,
        packages: [
          {
            id: `pkg-custom-${prev.packages.length + 1}`,
            name: cleanName,
            priceKes: Math.round(parsedPrice),
            validityLabel: newPkgValidity.trim() || "24 hrs",
            speedLabel: newPkgSpeed.trim() || "15 Mbps down / 8 Mbps up",
            fupLabel: "Synthetic demo plan",
          },
          ...prev.packages,
        ],
      }),
      `Added synthetic package "${cleanName}" (KES ${Math.round(parsedPrice)}).`,
    );
    setNewPkgName("");
  }

  function handleGenerateVouchers(event: React.FormEvent) {
    event.preventDefault();
    const qty = Math.min(10, Math.max(1, Number(batchQty) || 1));
    const cleanPrefix = (batchPrefix.trim().toUpperCase().replace(/[^A-Z0-9-]/g, "") || "SN").slice(
      0,
      10,
    );

    updateState(
      (prev) => {
        const startNum = 2000 + prev.vouchers.length;
        const created = Array.from({ length: qty }, (_, idx) => ({
          code: `${cleanPrefix}-${startNum + idx}`,
          packageName: batchPkgName || prev.packages[0]?.name || "24 Hour Unlimited",
          status: "AVAILABLE" as const,
          createdAt: "Just generated",
        }));
        return {
          ...prev,
          vouchers: [...created, ...prev.vouchers],
        };
      },
      `Generated ${qty} synthetic voucher code(s) for ${batchPkgName}.`,
    );
  }

  function handleRevokeVoucher(code: string) {
    updateState(
      (prev) => ({
        ...prev,
        vouchers: prev.vouchers.map((v) => (v.code === code ? { ...v, status: "REVOKED" } : v)),
      }),
      `Revoked voucher ${code}.`,
    );
  }

  function handlePortalRedeemVoucher(event: React.FormEvent) {
    event.preventDefault();
    const normalized = portalCode.trim().toUpperCase();
    const match = state.vouchers.find((v) => v.code.toUpperCase() === normalized);
    if (!match) {
      setPortalResult({
        ok: false,
        text: "Voucher code not found in synthetic demo store. Copy an AVAILABLE code from Step 3.",
      });
      return;
    }
    if (match.status !== "AVAILABLE") {
      setPortalResult({
        ok: false,
        text: `Voucher ${match.code} is already ${match.status}.`,
      });
      return;
    }

    updateState(
      (prev) => ({
        ...prev,
        vouchers: prev.vouchers.map((v) =>
          v.code === match.code ? { ...v, status: "REDEEMED" } : v,
        ),
        routers: prev.routers.map((r, idx) =>
          idx === 0 ? { ...r, activeSessions: r.activeSessions + 1 } : r,
        ),
      }),
      `Simulated voucher redemption for ${match.code}.`,
    );
    setPortalResult({
      ok: true,
      text: `Voucher ${match.code} (${match.packageName}) activated! Simulated MikroTik hotspot login complete.`,
    });
    setPortalCode("");
  }

  function handleSimulatedFleetPoll() {
    updateState(
      (prev) => ({
        ...prev,
        routers: prev.routers.map((r) =>
          r.id === "rtr-3"
            ? { ...r, status: "ONLINE", cpuPct: 49, latencyMs: 18 }
            : { ...r, latencyMs: Math.max(6, r.latencyMs - 1) },
        ),
        lastPollLabel: "Synthetic poll completed just now",
      }),
      "Ran simulated router fleet health poll (all routers healthy in memory).",
    );
  }

  function handleResolveFinding(id: string) {
    updateState(
      (prev) => ({
        ...prev,
        findings: prev.findings.map((f) => (f.id === id ? { ...f, status: "RESOLVED" } : f)),
      }),
      `Marked reconciliation finding ${id} as RESOLVED.`,
    );
  }

  function handleIncidentTransition(
    id: string,
    nextStatus: "ACKNOWLEDGED" | "SUPPRESSED" | "RESOLVED",
  ) {
    updateState(
      (prev) => ({
        ...prev,
        incidents: prev.incidents.map((inc) =>
          inc.id === id ? { ...inc, status: nextStatus } : inc,
        ),
      }),
      `Transitioned incident ${id} to ${nextStatus}.`,
    );
  }

  const kpis = selectWorkspaceKpis(state);
  const {
    totalSessions,
    onlineRouters,
    availableVouchers,
    confirmedKes,
    openFindings,
    openIncidents,
  } = kpis;

  const currentStep = DEMO_STEPS[state.activeStep] ?? DEMO_STEPS[0];

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Persistent Synthetic Demo Mode Banner */}
      <div className="border-b border-indigo-200 bg-indigo-950 text-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
          <div className="flex flex-wrap items-center gap-2.5 text-xs">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-500/30 px-2.5 py-1 font-semibold text-indigo-100 ring-1 ring-indigo-400/40">
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              Synthetic Demo Mode — Isolated Illustrative Data
            </span>
            <span className="text-indigo-200">
              Workspace: <strong className="text-white">{state.ispBrandName}</strong> (
              {workspaceMode === "bi"
                ? "Business Intelligence"
                : `Step ${state.activeStep + 1} of ${DEMO_STEPS.length}`}
              )
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleReset}
              className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-400/40 bg-indigo-900/70 px-3 py-1.5 text-xs font-semibold text-indigo-100 transition hover:bg-indigo-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-indigo-950"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              Reset Demo
            </button>
            <Link
              href="/contact"
              className="rounded-lg bg-sky-700 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-sky-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300 focus-visible:ring-offset-2 focus-visible:ring-offset-indigo-950"
            >
              Request Live Walkthrough
            </Link>
          </div>
        </div>
      </div>

      {/* Main Sandbox Shell */}
      <div className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        {announcement && (
          <div
            role="status"
            aria-live="polite"
            className="mb-5 flex items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-900"
          >
            <span className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden="true" />
              {announcement}
            </span>
            <button
              type="button"
              onClick={() => setAnnouncement(null)}
              className="text-emerald-700 underline hover:text-emerald-900"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* Workspace Mode Toggle: Guided Operations (6 Steps) | Business Intelligence */}
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <div
            className="relative w-full sm:w-auto"
            onMouseEnter={() => setShowModeTooltip(true)}
            onMouseLeave={() => setShowModeTooltip(false)}
            onFocus={() => setShowModeTooltip(true)}
            onBlur={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget)) {
                setShowModeTooltip(false);
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setShowModeTooltip(false);
              }
            }}
          >
            <div
              role="tablist"
              aria-label="Switch between Guided Demo and Business Intelligence views"
              aria-describedby="workspace-mode-tooltip"
              className="inline-flex w-full rounded-xl border border-slate-200 bg-white p-1 shadow-2xs sm:w-auto"
            >
              <button
                type="button"
                role="tab"
                aria-selected={workspaceMode === "guided"}
                onClick={() => {
                  setWorkspaceMode("guided");
                  setShowModeTooltip(false);
                }}
                className={`inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-1 sm:flex-initial sm:px-3.5 ${
                  workspaceMode === "guided"
                    ? "bg-sky-700 text-white shadow-2xs"
                    : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`}
              >
                <LayoutGrid className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>Guided Operations (6 Steps)</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={workspaceMode === "bi"}
                onClick={() => {
                  setWorkspaceMode("bi");
                  setShowModeTooltip(false);
                }}
                className={`inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-1 sm:flex-initial sm:px-3.5 ${
                  workspaceMode === "bi"
                    ? "bg-sky-700 text-white shadow-2xs"
                    : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`}
              >
                <BarChart3 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>Business Intelligence</span>
              </button>
            </div>
            <div
              id="workspace-mode-tooltip"
              role="tooltip"
              hidden={!showModeTooltip}
              className="absolute left-0 top-full z-20 mt-2 max-w-[calc(100vw-2rem)] rounded-lg bg-slate-900 px-3 py-2 text-[11px] leading-snug text-white shadow-lg sm:w-72"
            >
              Switch between the 6-step Guided Demo and Business Intelligence analytics without
              resetting your active sandbox session.
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
            <span>Switching modes preserves your live synthetic sandbox session.</span>
            <span className="flex items-center gap-2">
              <Link
                href="/demo"
                className="font-semibold text-sky-700 underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 rounded"
              >
                Back to Demo Overview
              </Link>
              <span aria-hidden="true">·</span>
              <Link
                href="/pricing"
                className="font-semibold text-sky-700 underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 rounded"
              >
                Pricing
              </Link>
            </span>
          </div>
        </div>

        {workspaceMode === "bi" ? (
          <BusinessIntelligenceView state={state} onAnnouncement={setAnnouncement} />
        ) : (
          <>
        {/* 6-Step Horizontal Navigation */}
        <nav aria-label="Guided demo steps" className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {DEMO_STEPS.map((step) => {
            const active = step.id === state.activeStep;
            return (
              <button
                key={step.id}
                type="button"
                aria-current={active ? "step" : undefined}
                onClick={() =>
                  updateState((prev) => ({ ...prev, activeStep: step.id }))
                }
                className={`rounded-xl border px-3 py-2.5 text-left text-xs font-semibold transition ${
                  active
                    ? "border-sky-700 bg-sky-700 text-white shadow-xs"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                }`}
              >
                {step.short}
              </button>
            );
          })}
        </nav>

        {/* Active Step Header */}
        <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white px-6 py-4 shadow-2xs">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-sky-700">
              Guided Walkthrough · Step {state.activeStep + 1} of {DEMO_STEPS.length}
            </p>
            <h1 className="mt-0.5 text-xl font-bold text-slate-900">{currentStep.title}</h1>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={state.activeStep === 0}
              onClick={() =>
                updateState((prev) => ({
                  ...prev,
                  activeStep: Math.max(0, prev.activeStep - 1),
                }))
              }
              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-40"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Previous
            </button>
            <button
              type="button"
              disabled={state.activeStep === DEMO_STEPS.length - 1}
              onClick={() =>
                updateState((prev) => ({
                  ...prev,
                  activeStep: Math.min(DEMO_STEPS.length - 1, prev.activeStep + 1),
                }))
              }
              className="inline-flex items-center gap-1 rounded-lg bg-sky-700 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-sky-800 disabled:opacity-40"
            >
              Next Step
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>

        {/* Step 1: Overview & KPIs */}
        {state.activeStep === 0 && (
          <section className="mt-6 space-y-6">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span>Active RADIUS Sessions</span>
                  <Wifi className="h-4 w-4 text-sky-600" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-bold tabular-nums text-slate-900">
                  {totalSessions}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  Across {onlineRouters}/{state.routers.length} online MikroTik routers
                </p>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span>Published Wi-Fi Packages</span>
                  <Package className="h-4 w-4 text-indigo-600" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-bold tabular-nums text-slate-900">
                  {state.packages.length}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {availableVouchers} available voucher code(s)
                </p>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span>Sample Confirmed Settlements</span>
                  <CreditCard className="h-4 w-4 text-emerald-600" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-bold tabular-nums text-slate-900">
                  KES {confirmedKes.toLocaleString()}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {state.customers.length} synthetic customer accounts
                </p>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span>Open Ops &amp; NOC Items</span>
                  <AlertOctagon className="h-4 w-4 text-amber-600" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-bold tabular-nums text-slate-900">
                  {openFindings + openIncidents}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {openFindings} reconciliation · {openIncidents} NOC incident(s)
                </p>
              </div>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-2xs">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-base font-bold text-slate-900">Interactive Sandbox Guide</h2>
                <button
                  type="button"
                  onClick={() => setWorkspaceMode("bi")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-700 transition hover:bg-sky-100"
                >
                  <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
                  Open Business Intelligence
                </button>
              </div>
              <p className="mt-1.5 text-sm text-slate-600">
                Every mutation you make in this sandbox stays strictly in your browser session —
                zero real payments, routers, or tenant databases are touched. Try creating a
                package in Step 2, generating a voucher in Step 3, redeeming it in Step 4, polling
                routers in Step 5, and resolving NOC incidents in Step 6.
              </p>
            </div>
          </section>
        )}

        {/* Step 2: Customers & Packages */}
        {state.activeStep === 1 && (
          <section className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="space-y-6 lg:col-span-7">
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <div className="flex items-center gap-2">
                  <Package className="h-4 w-4 text-sky-600" aria-hidden="true" />
                  <h2 className="text-base font-bold text-slate-900">
                    Active Wi-Fi Packages ({state.packages.length})
                  </h2>
                </div>
                <div className="mt-4 space-y-2.5">
                  {state.packages.map((pkg) => (
                    <div
                      key={pkg.id}
                      className="flex items-center justify-between rounded-xl border border-slate-100 bg-slate-50 px-4 py-3 text-sm"
                    >
                      <div>
                        <p className="font-semibold text-slate-900">{pkg.name}</p>
                        <p className="text-xs text-slate-500">
                          {pkg.validityLabel} · {pkg.speedLabel} · {pkg.fupLabel}
                        </p>
                      </div>
                      <span className="font-bold tabular-nums text-slate-900">
                        KES {pkg.priceKes}
                      </span>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <div className="flex items-center gap-2">
                  <Users className="h-4 w-4 text-sky-600" aria-hidden="true" />
                  <h2 className="text-base font-bold text-slate-900">
                    Customer Directory ({state.customers.length})
                  </h2>
                </div>
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 text-slate-500">
                        <th className="pb-2 font-semibold">Customer</th>
                        <th className="pb-2 font-semibold">Type</th>
                        <th className="pb-2 font-semibold">Package</th>
                        <th className="pb-2 font-semibold">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {state.customers.map((c) => (
                        <tr key={c.id}>
                          <td className="py-2.5">
                            <p className="font-semibold text-slate-900">{c.fullName}</p>
                            <p className="font-mono text-[11px] text-slate-500">{c.phone}</p>
                          </td>
                          <td className="py-2.5 font-mono text-[11px] text-slate-600">{c.type}</td>
                          <td className="py-2.5 text-slate-700">{c.activePackage}</td>
                          <td className="py-2.5">
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                                c.status === "ACTIVE"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-amber-100 text-amber-800"
                              }`}
                            >
                              {c.status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            <form
              onSubmit={handleCreatePackage}
              className="h-fit rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-5"
            >
              <h2 className="text-base font-bold text-slate-900">Create Synthetic Wi-Fi Package</h2>
              <p className="mt-1 text-xs text-slate-500">
                New packages appear immediately in your catalog and in the Step 4 Captive Portal.
              </p>
              <div className="mt-4 space-y-3">
                <div>
                  <label htmlFor="demoPkgName" className="block text-xs font-semibold text-slate-700">
                    Package name
                  </label>
                  <input
                    id="demoPkgName"
                    type="text"
                    required
                    value={newPkgName}
                    onChange={(e) => setNewPkgName(e.target.value)}
                    placeholder="e.g. Weekend Booster"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="demoPkgPrice" className="block text-xs font-semibold text-slate-700">
                      Price (KES)
                    </label>
                    <input
                      id="demoPkgPrice"
                      type="number"
                      min={1}
                      required
                      value={newPkgPrice}
                      onChange={(e) => setNewPkgPrice(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                    />
                  </div>
                  <div>
                    <label htmlFor="demoPkgVal" className="block text-xs font-semibold text-slate-700">
                      Validity
                    </label>
                    <input
                      id="demoPkgVal"
                      type="text"
                      value={newPkgValidity}
                      onChange={(e) => setNewPkgValidity(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="demoPkgSpeed" className="block text-xs font-semibold text-slate-700">
                    Speed policy
                  </label>
                  <input
                    id="demoPkgSpeed"
                    type="text"
                    value={newPkgSpeed}
                    onChange={(e) => setNewPkgSpeed(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <button
                  type="submit"
                  className="inline-flex w-full items-center justify-center gap-1.5 rounded-xl bg-sky-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-sky-700"
                >
                  <Plus className="h-4 w-4" aria-hidden="true" />
                  Add Package to Demo
                </button>
              </div>
            </form>
          </section>
        )}

        {/* Step 3: Voucher Management */}
        {state.activeStep === 2 && (
          <section className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12">
            <form
              onSubmit={handleGenerateVouchers}
              className="h-fit rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-5"
            >
              <div className="flex items-center gap-2">
                <Ticket className="h-4 w-4 text-sky-600" aria-hidden="true" />
                <h2 className="text-base font-bold text-slate-900">Generate Voucher Batch</h2>
              </div>
              <div className="mt-4 space-y-3">
                <div>
                  <label htmlFor="batchPkg" className="block text-xs font-semibold text-slate-700">
                    Package
                  </label>
                  <select
                    id="batchPkg"
                    value={batchPkgName}
                    onChange={(e) => setBatchPkgName(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  >
                    {state.packages.map((p) => (
                      <option key={p.id} value={p.name}>
                        {p.name} (KES {p.priceKes})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label htmlFor="batchPrefix" className="block text-xs font-semibold text-slate-700">
                      Code prefix
                    </label>
                    <input
                      id="batchPrefix"
                      type="text"
                      value={batchPrefix}
                      onChange={(e) => setBatchPrefix(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm uppercase"
                    />
                  </div>
                  <div>
                    <label htmlFor="batchQty" className="block text-xs font-semibold text-slate-700">
                      Quantity (1–10)
                    </label>
                    <input
                      id="batchQty"
                      type="number"
                      min={1}
                      max={10}
                      value={batchQty}
                      onChange={(e) => setBatchQty(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                    />
                  </div>
                </div>
                <button
                  type="submit"
                  className="w-full rounded-xl bg-sky-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-sky-700"
                >
                  Generate Synthetic Codes
                </button>
              </div>
            </form>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-7">
              <h2 className="text-base font-bold text-slate-900">
                Voucher Codes ({state.vouchers.length})
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Copy any AVAILABLE code to test redemption in Step 4, or click Revoke to invalidate it.
              </p>
              <div className="mt-4 space-y-2">
                {state.vouchers.map((v) => (
                  <div
                    key={v.code}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50 px-3.5 py-2.5 text-xs"
                  >
                    <div>
                      <span className="font-mono font-bold text-slate-900">{v.code}</span>
                      <span className="ml-2 text-slate-600">{v.packageName}</span>
                    </div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          v.status === "AVAILABLE"
                            ? "bg-emerald-100 text-emerald-800"
                            : v.status === "REDEEMED"
                              ? "bg-sky-100 text-sky-800"
                              : "bg-rose-100 text-rose-800"
                        }`}
                      >
                        {v.status}
                      </span>
                      {v.status === "AVAILABLE" && (
                        <button
                          type="button"
                          onClick={() => handleRevokeVoucher(v.code)}
                          className="rounded-md border border-rose-200 bg-white px-2 py-1 text-[11px] font-semibold text-rose-700 hover:bg-rose-50"
                        >
                          Revoke
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </section>
        )}

        {/* Step 4: Captive Portal Preview & Simulated M-Pesa Checkout */}
        {state.activeStep === 3 && (
          <MpesaCheckoutSimulator
            state={state}
            portalCode={portalCode}
            onPortalCodeChange={setPortalCode}
            onPortalRedeemVoucher={handlePortalRedeemVoucher}
            portalResult={portalResult}
            onAnnouncement={setAnnouncement}
            onNavigateStep={(stepIndex) =>
              updateState((prev) => ({ ...prev, activeStep: stepIndex }))
            }
          />
        )}

        {/* Step 5: Network Fleet */}
        {state.activeStep === 4 && (
          <section className="mt-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-2xs">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <Radio className="h-4 w-4 text-sky-600" aria-hidden="true" />
                  <h2 className="text-base font-bold text-slate-900">MikroTik Router Fleet</h2>
                </div>
                <p className="mt-0.5 text-xs text-slate-500">{state.lastPollLabel}</p>
              </div>
              <button
                type="button"
                onClick={handleSimulatedFleetPoll}
                className="inline-flex items-center gap-1.5 rounded-xl bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-700"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Run Synthetic Health Poll
              </button>
            </div>

            {/* Mobile stacked router cards (< 640px) */}
            <div className="mt-5 space-y-3 sm:hidden" data-testid="router-fleet-mobile">
              {state.routers.map((r) => (
                <article
                  key={r.id}
                  className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="font-semibold text-slate-900">{r.name}</p>
                      <p className="text-[11px] text-slate-500">{r.site}</p>
                    </div>
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                        r.status === "ONLINE"
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-amber-100 text-amber-800"
                      }`}
                    >
                      {r.status}
                    </span>
                  </div>
                  <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 border-t border-slate-200/80 pt-3">
                    <div>
                      <dt className="text-[11px] text-slate-500">NAS IP</dt>
                      <dd className="font-mono font-medium text-slate-700">{r.nasIp}</dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">CPU / Mem</dt>
                      <dd className="tabular-nums font-medium text-slate-700">
                        {r.cpuPct}% / {r.memoryPct}%
                      </dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Latency</dt>
                      <dd className="tabular-nums font-medium text-slate-700">{r.latencyMs} ms</dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-slate-500">Active Sessions</dt>
                      <dd className="font-semibold tabular-nums text-slate-900">
                        {r.activeSessions}
                      </dd>
                    </div>
                  </dl>
                </article>
              ))}
            </div>

            {/* Desktop 6-column router table (sm+) */}
            <div className="mt-5 hidden overflow-x-auto sm:block" data-testid="router-fleet-desktop">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-slate-200 text-slate-500">
                    <th className="pb-2.5 font-semibold">Router / Site</th>
                    <th className="pb-2.5 font-semibold">NAS IP</th>
                    <th className="pb-2.5 font-semibold">Status</th>
                    <th className="pb-2.5 font-semibold">CPU / Mem</th>
                    <th className="pb-2.5 font-semibold">Latency</th>
                    <th className="pb-2.5 font-semibold">Active Sessions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {state.routers.map((r) => (
                    <tr key={r.id}>
                      <td className="py-3">
                        <p className="font-semibold text-slate-900">{r.name}</p>
                        <p className="text-[11px] text-slate-500">{r.site}</p>
                      </td>
                      <td className="py-3 font-mono text-slate-600">{r.nasIp}</td>
                      <td className="py-3">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            r.status === "ONLINE"
                              ? "bg-emerald-100 text-emerald-800"
                              : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {r.status}
                        </span>
                      </td>
                      <td className="py-3 tabular-nums text-slate-700">
                        {r.cpuPct}% / {r.memoryPct}%
                      </td>
                      <td className="py-3 tabular-nums text-slate-700">{r.latencyMs} ms</td>
                      <td className="py-3 font-semibold tabular-nums text-slate-900">
                        {r.activeSessions}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* Step 6: Payments, Reconciliation & NOC */}
        {state.activeStep === 5 && (
          <section className="mt-6 space-y-6">
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
              <h2 className="text-base font-bold text-slate-900">
                Immutable Payment Ledger (Synthetic Sample)
              </h2>
              <div className="mt-4 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-200 text-slate-500">
                      <th className="pb-2 font-semibold">Receipt</th>
                      <th className="pb-2 font-semibold">Customer</th>
                      <th className="pb-2 font-semibold">Package</th>
                      <th className="pb-2 font-semibold">Amount</th>
                      <th className="pb-2 font-semibold">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {state.payments.map((p) => (
                      <tr key={p.id}>
                        <td className="py-2.5 font-mono font-semibold text-slate-900">
                          {p.receipt}
                        </td>
                        <td className="py-2.5 text-slate-700">{p.customerName}</td>
                        <td className="py-2.5 text-slate-700">{p.packageName}</td>
                        <td className="py-2.5 font-semibold tabular-nums text-slate-900">
                          KES {p.amountKes}
                        </td>
                        <td className="py-2.5">
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                              p.status === "CONFIRMED"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-amber-100 text-amber-800"
                            }`}
                          >
                            {p.status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <h2 className="text-base font-bold text-slate-900">Reconciliation Findings</h2>
                <div className="mt-4 space-y-3">
                  {state.findings.map((f) => (
                    <div
                      key={f.id}
                      className="rounded-xl border border-slate-100 bg-slate-50 p-3.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-900">{f.ruleCode}</span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            f.status === "RESOLVED"
                              ? "bg-emerald-100 text-emerald-800"
                              : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {f.status}
                        </span>
                      </div>
                      <p className="mt-1.5 text-slate-600">{f.summary}</p>
                      {f.status === "OPEN" && (
                        <button
                          type="button"
                          onClick={() => handleResolveFinding(f.id)}
                          className="mt-2.5 rounded-lg bg-sky-600 px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-sky-700"
                        >
                          Resolve Finding
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
                <h2 className="text-base font-bold text-slate-900">NOC Incidents</h2>
                <div className="mt-4 space-y-3">
                  {state.incidents.map((inc) => (
                    <div
                      key={inc.id}
                      className="rounded-xl border border-slate-100 bg-slate-50 p-3.5 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-slate-900">{inc.title}</span>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                            inc.status === "RESOLVED"
                              ? "bg-emerald-100 text-emerald-800"
                              : inc.status === "SUPPRESSED"
                                ? "bg-slate-200 text-slate-700"
                                : "bg-rose-100 text-rose-800"
                          }`}
                        >
                          {inc.status}
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-500">
                        {inc.source} · {inc.detectedLabel}
                      </p>
                      {inc.status !== "RESOLVED" && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          {inc.status === "OPEN" && (
                            <button
                              type="button"
                              onClick={() => handleIncidentTransition(inc.id, "ACKNOWLEDGED")}
                              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                            >
                              Acknowledge
                            </button>
                          )}
                          {inc.status !== "SUPPRESSED" && (
                            <button
                              type="button"
                              onClick={() => handleIncidentTransition(inc.id, "SUPPRESSED")}
                              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                            >
                              Suppress Maintenance
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => handleIncidentTransition(inc.id, "RESOLVED")}
                            className="rounded-lg bg-emerald-600 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-emerald-700"
                          >
                            Resolve Incident
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </section>
        )}
          </>
        )}
      </div>
    </div>
  );
}
