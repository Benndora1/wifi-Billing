"use client";

import {
  AlertTriangle,
  CheckCircle2,
  CreditCard,
  RefreshCw,
  ShieldCheck,
  Smartphone,
  Ticket,
  Wifi,
  XCircle,
} from "lucide-react";
import { useState } from "react";

import {
  advanceDemoMpesaPayment,
  clearActiveDemoSimulation,
  initiateDemoMpesaPayment,
  InvalidDemoPhoneError,
  retryDemoClaimCredentials,
  type DemoPaymentScenario,
  type DemoWorkspaceState,
} from "@/lib/demo-store";

interface MpesaCheckoutSimulatorProps {
  state: DemoWorkspaceState;
  portalCode: string;
  onPortalCodeChange: (value: string) => void;
  onPortalRedeemVoucher: (event: React.FormEvent) => void;
  portalResult: { ok: boolean; text: string } | null;
  onAnnouncement: (message: string) => void;
  onNavigateStep: (stepIndex: number) => void;
}

const SCENARIO_OPTIONS: { value: DemoPaymentScenario; label: string; hint: string }[] = [
  {
    value: "HAPPY_PATH",
    label: "Successful payment",
    hint: "STK Push → Verified → Provisioned → Connected",
  },
  {
    value: "FAILED",
    label: "Payment failed / cancelled",
    hint: "Subscriber cancels PIN prompt; safe retry available",
  },
  {
    value: "AMBIGUOUS",
    label: "Ambiguous payment requiring reconciliation",
    hint: "Uncertain provider outcome → Do not pay again + OPEN finding",
  },
  {
    value: "LOST_CLAIM_RESPONSE",
    label: "Lost credential-claim response",
    hint: "Response drops mid-claim → Retry Wi-Fi Login recovers safely",
  },
];

const NEXT_STEP_BUTTON_LABELS: Record<string, string> = {
  PENDING_CONFIRMATION: "Simulate Next Step",
  CONFIRMED: "Queue Synthetic Provisioning",
  PROVISIONING: "Verify Synthetic Provisioning",
  ACTIVE: "Claim Synthetic Credentials",
};

export function MpesaCheckoutSimulator({
  state,
  portalCode,
  onPortalCodeChange,
  onPortalRedeemVoucher,
  portalResult,
  onAnnouncement,
  onNavigateStep,
}: MpesaCheckoutSimulatorProps) {
  const [portalTab, setPortalTab] = useState<"mpesa" | "voucher">("mpesa");
  const [selectedPkgId, setSelectedPkgId] = useState<string>(state.packages[0]?.id ?? "");
  const [phoneInput, setPhoneInput] = useState("0712345678");
  const [scenario, setScenario] = useState<DemoPaymentScenario>("HAPPY_PATH");
  const [formError, setFormError] = useState<string | null>(null);

  const effectivePkg =
    state.packages.find((p) => p.id === selectedPkgId) ?? state.packages[0] ?? null;
  const sim = state.activeSimulation;

  function handleInitiate(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (!effectivePkg) {
      setFormError("Select a package first.");
      return;
    }
    try {
      const created = initiateDemoMpesaPayment({
        packageId: effectivePkg.id,
        rawPhone: phoneInput,
        scenario,
      });
      onAnnouncement(
        `Simulated STK Push initiated (${created.reference}) for ${created.packageSnapshot.name}.`,
      );
    } catch (err) {
      if (err instanceof InvalidDemoPhoneError) {
        setFormError(err.message);
      } else {
        setFormError("Unable to start simulated checkout.");
      }
    }
  }

  function handleAdvance() {
    const next = advanceDemoMpesaPayment();
    onAnnouncement(`Simulated payment ${next.reference} transitioned to ${next.state}.`);
  }

  function handleRetryClaim() {
    const { simulation } = retryDemoClaimCredentials();
    onAnnouncement(
      `Recovered original synthetic credentials for ${simulation.reference} without repeating payment.`,
    );
  }

  function handleSafeRetryOrNew() {
    clearActiveDemoSimulation();
    setFormError(null);
    onAnnouncement("Ready to start a new synthetic checkout scenario.");
  }

  return (
    <section className="mt-6 grid grid-cols-1 items-start gap-6 lg:grid-cols-12">
      {/* Left: Branded Captive Portal Phone Frame */}
      <div className="mx-auto w-full max-w-sm rounded-[2rem] border-4 border-slate-900 bg-white p-4 shadow-xl lg:col-span-5">
        <div className="mb-2.5 flex flex-wrap items-center justify-between gap-1.5 px-1 text-[11px]">
          <span className="font-semibold text-slate-600">Captive Portal Simulator</span>
          <span className="shrink-0 whitespace-nowrap rounded-full bg-indigo-100 px-2 py-0.5 text-[10px] font-semibold text-indigo-800 sm:text-[11px]">
            Simulated · Not Real M-Pesa
          </span>
        </div>

        <div className="rounded-xl bg-sky-600 p-4 text-white">
          <div className="flex items-center gap-2">
            <Smartphone className="h-4 w-4" aria-hidden="true" />
            <p className="text-sm font-bold">{state.ispBrandName}</p>
          </div>
          <p className="mt-0.5 text-[11px] text-sky-100">
            Demonstration simulator synced with your synthetic packages &amp; vouchers
          </p>
        </div>

        {/* Purchase Tabs: Buy with M-Pesa / Redeem Voucher */}
        <div
          role="tablist"
          aria-label="Portal checkout method"
          className="mt-3 grid grid-cols-2 gap-1 rounded-xl border border-slate-200 bg-slate-100 p-1"
          onKeyDown={(e) => {
            if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
              e.preventDefault();
              const nextTab = portalTab === "mpesa" ? "voucher" : "mpesa";
              setPortalTab(nextTab);
              document.getElementById(`demo-portal-tab-${nextTab}`)?.focus();
            }
          }}
        >
          <button
            id="demo-portal-tab-mpesa"
            type="button"
            role="tab"
            aria-selected={portalTab === "mpesa"}
            aria-controls="demo-portal-panel"
            onClick={() => setPortalTab("mpesa")}
            className={`flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-semibold transition ${
              portalTab === "mpesa"
                ? "bg-white text-slate-900 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <CreditCard className="h-3.5 w-3.5" aria-hidden="true" />
            Buy with M-Pesa
          </button>
          <button
            id="demo-portal-tab-voucher"
            type="button"
            role="tab"
            aria-selected={portalTab === "voucher"}
            aria-controls="demo-portal-panel"
            onClick={() => setPortalTab("voucher")}
            className={`flex min-h-[44px] items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-semibold transition ${
              portalTab === "voucher"
                ? "bg-white text-slate-900 shadow-2xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
            Redeem Voucher
          </button>
        </div>

        {/* Tab 1: Buy with M-Pesa */}
        {portalTab === "mpesa" && (
          <div id="demo-portal-panel" role="tabpanel" aria-labelledby="demo-portal-tab-mpesa" className="mt-3">
            {!sim ? (
              <form onSubmit={handleInitiate} noValidate className="space-y-3">
                {formError && (
                  <div
                    role="alert"
                    className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700"
                  >
                    {formError}
                  </div>
                )}

                <div>
                  <p className="text-xs font-semibold text-slate-700">1. Select Package</p>
                  <div
                    role="radiogroup"
                    aria-label="Simulated Wi-Fi packages"
                    className="mt-1.5 space-y-1.5"
                  >
                    {state.packages.map((pkg) => {
                      const active = effectivePkg?.id === pkg.id;
                      return (
                        <button
                          key={pkg.id}
                          type="button"
                          role="radio"
                          aria-checked={active}
                          onClick={() => setSelectedPkgId(pkg.id)}
                          className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition ${
                            active
                              ? "border-sky-600 bg-sky-50/70 ring-1 ring-sky-600"
                              : "border-slate-200 bg-slate-50 hover:border-slate-300"
                          }`}
                        >
                          <div>
                            <p className="font-semibold text-slate-900">{pkg.name}</p>
                            <p className="text-[11px] text-slate-500">{pkg.validityLabel}</p>
                          </div>
                          <span className="font-bold tabular-nums text-sky-700">
                            KES {pkg.priceKes}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <label
                    htmlFor="simMpesaPhone"
                    className="block text-xs font-semibold text-slate-700"
                  >
                    2. Demo Phone Number (Kenyan or E.164)
                  </label>
                  <input
                    id="simMpesaPhone"
                    type="tel"
                    value={phoneInput}
                    onChange={(e) => setPhoneInput(e.target.value)}
                    placeholder="0712345678 or +254712345678"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-xs text-slate-900"
                  />
                </div>

                <div>
                  <label
                    htmlFor="simScenario"
                    className="block text-xs font-semibold text-slate-700"
                  >
                    3. Demonstration Scenario
                  </label>
                  <select
                    id="simScenario"
                    value={scenario}
                    onChange={(e) => setScenario(e.target.value as DemoPaymentScenario)}
                    className="mt-1 h-9 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs leading-tight text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
                  >
                    {SCENARIO_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                <button
                  type="submit"
                  className="w-full rounded-xl bg-sky-600 py-2.5 text-xs font-semibold text-white shadow-2xs transition hover:bg-sky-700"
                >
                  Simulate M-Pesa STK Push
                  {effectivePkg ? ` (KES ${effectivePkg.priceKes})` : ""}
                </button>
              </form>
            ) : (
              <div
                aria-live="polite"
                className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs"
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="font-bold text-slate-900">{sim.packageSnapshot.name}</p>
                    <p className="text-[11px] text-slate-500">
                      KES {sim.packageSnapshot.priceKes} · Ref{" "}
                      <span className="font-mono font-semibold text-slate-800">
                        {sim.reference}
                      </span>
                    </p>
                  </div>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      sim.state === "CLAIMED" || sim.state === "CLAIM_RECOVERED"
                        ? "bg-emerald-100 text-emerald-800"
                        : sim.state === "FAILED"
                          ? "bg-rose-100 text-rose-800"
                          : sim.state === "RECONCILIATION_REQUIRED" ||
                              sim.state === "CLAIM_RESPONSE_LOST"
                            ? "bg-amber-100 text-amber-900"
                            : "bg-sky-100 text-sky-800"
                    }`}
                  >
                    {sim.state.replaceAll("_", " ")}
                  </span>
                </div>

                {/* State-specific customer messaging */}
                {sim.state === "PENDING_CONFIRMATION" && (
                  <p className="text-slate-700">
                    Waiting for payment confirmation on{" "}
                    <span className="font-mono font-semibold">{sim.phoneE164}</span>. Click below
                    to advance the simulated M-Pesa response.
                  </p>
                )}

                {sim.state === "CONFIRMED" && (
                  <p className="text-slate-700">
                    Payment confirmed and recorded in the synthetic ledger. Ready to queue
                    provisioning.
                  </p>
                )}

                {sim.state === "PROVISIONING" && (
                  <p className="text-slate-700">
                    Provisioning synthetic hotspot access ({sim.packageSnapshot.speedLabel})...
                  </p>
                )}

                {sim.state === "ACTIVE" && (
                  <p className="text-slate-700">
                    Wi-Fi access is provisioned and ready. Claim synthetic credentials to connect.
                  </p>
                )}

                {(sim.state === "CLAIMED" || sim.state === "CLAIM_RECOVERED") && (
                  <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-emerald-900">
                    <div className="flex items-center gap-1.5 font-bold">
                      <Wifi className="h-4 w-4 text-emerald-600" aria-hidden="true" />
                      <span>
                        {sim.state === "CLAIM_RECOVERED"
                          ? "Simulated Wi-Fi Connected (Recovered)"
                          : "Simulated Wi-Fi Connected"}
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] text-emerald-800">
                      Simulated hotspot login completed for {sim.packageSnapshot.name} (
                      {sim.packageSnapshot.validityLabel}). No real MikroTik router or network call
                      was made.
                    </p>
                  </div>
                )}

                {sim.state === "FAILED" && (
                  <div className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-rose-800">
                    <div className="flex items-center gap-1.5 font-bold">
                      <XCircle className="h-4 w-4 text-rose-600" aria-hidden="true" />
                      <span>Payment Failed / Cancelled</span>
                    </div>
                    <p className="mt-1 text-[11px]">
                      The simulated M-Pesa prompt was cancelled. No confirmed payment or active
                      session was created.
                    </p>
                  </div>
                )}

                {sim.state === "RECONCILIATION_REQUIRED" && (
                  <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-amber-950">
                    <div className="flex items-center gap-1.5 font-bold">
                      <AlertTriangle className="h-4 w-4 text-amber-600" aria-hidden="true" />
                      <span>Do not pay again yet.</span>
                    </div>
                    <p className="mt-1 text-[11px]">
                      Payment status for reference{" "}
                      <span className="font-mono font-bold">{sim.reference}</span> needs operator
                      verification. An OPEN reconciliation finding has been logged in Step 6.
                    </p>
                  </div>
                )}

                {sim.state === "CLAIM_RESPONSE_LOST" && (
                  <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-amber-950">
                    <div className="flex items-center gap-1.5 font-bold">
                      <RefreshCw className="h-4 w-4 text-amber-600" aria-hidden="true" />
                      <span>Credential-Claim Response Lost</span>
                    </div>
                    <p className="mt-1 text-[11px]">
                      The network dropped before credentials arrived. Your original payment is NOT
                      repeated — tap Retry Wi-Fi Login to recover the exact credentials.
                    </p>
                  </div>
                )}

                {/* Action controls */}
                <div className="flex flex-col gap-2 pt-1">
                  {NEXT_STEP_BUTTON_LABELS[sim.state] && (
                    <button
                      type="button"
                      onClick={handleAdvance}
                      className="w-full rounded-lg bg-sky-600 py-2 font-semibold text-white hover:bg-sky-700"
                    >
                      {NEXT_STEP_BUTTON_LABELS[sim.state]}
                    </button>
                  )}

                  {sim.state === "CLAIM_RESPONSE_LOST" && (
                    <button
                      type="button"
                      onClick={handleRetryClaim}
                      className="w-full rounded-lg bg-sky-600 py-2 font-semibold text-white hover:bg-sky-700"
                    >
                      Retry Wi-Fi Login
                    </button>
                  )}

                  {sim.state === "FAILED" && (
                    <button
                      type="button"
                      onClick={handleSafeRetryOrNew}
                      className="w-full rounded-lg bg-sky-600 py-2 font-semibold text-white hover:bg-sky-700"
                    >
                      Try Safe Retry
                    </button>
                  )}

                  {(sim.state === "CLAIMED" ||
                    sim.state === "CLAIM_RECOVERED" ||
                    sim.state === "RECONCILIATION_REQUIRED") && (
                    <button
                      type="button"
                      onClick={handleSafeRetryOrNew}
                      className="w-full rounded-lg border border-slate-300 bg-white py-2 font-semibold text-slate-700 hover:bg-slate-50"
                    >
                      Run Another Checkout Scenario
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Tab 2: Redeem Voucher (existing behavior preserved) */}
        {portalTab === "voucher" && (
          <div
            id="demo-portal-panel"
            role="tabpanel"
            aria-labelledby="demo-portal-tab-voucher"
            className="mt-3"
          >
            <form onSubmit={onPortalRedeemVoucher} className="space-y-2.5">
              <label
                htmlFor="demoPortalVoucher"
                className="block text-xs font-semibold text-slate-700"
              >
                Test Voucher Redemption
              </label>
              <input
                id="demoPortalVoucher"
                type="text"
                value={portalCode}
                onChange={(e) => onPortalCodeChange(e.target.value)}
                placeholder="e.g. SN-DEMO-1001"
                className="block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs uppercase"
              />
              <button
                type="submit"
                className="w-full rounded-lg bg-sky-600 py-2 text-xs font-semibold text-white hover:bg-sky-700"
              >
                Redeem Synthetic Voucher
              </button>
            </form>

            {portalResult && (
              <div
                role="status"
                className={`mt-3 rounded-lg border p-2.5 text-xs ${
                  portalResult.ok
                    ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                    : "border-rose-200 bg-rose-50 text-rose-700"
                }`}
              >
                {portalResult.text}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Right: Payment & Security Flow Inspector */}
      <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-7 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-sky-600" aria-hidden="true" />
            <div>
              <h2 className="text-base font-bold text-slate-900">
                Payment &amp; Security Flow Inspector
              </h2>
              <p className="text-xs text-slate-500">
                Simulated event timeline — illustrative security guarantees (no live backend)
              </p>
            </div>
          </div>
          <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-600">
            Simulated Events
          </span>
        </div>

        {sim ? (
          <div className="mt-4 space-y-3">
            <ol aria-label="Simulated payment security timeline" className="space-y-2.5">
              {sim.events.map((ev, index) => (
                <li
                  key={ev.id}
                  className="flex items-start gap-3 rounded-xl border border-slate-100 bg-slate-50 p-3 text-xs"
                >
                  <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sky-100 font-mono text-[10px] font-bold text-sky-800">
                    {index + 1}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="font-semibold text-slate-900">{ev.label}</p>
                      <span className="rounded bg-white px-1.5 py-0.5 font-mono text-[10px] font-medium text-slate-500 ring-1 ring-slate-200">
                        {ev.concept.replaceAll("_", " ")}
                      </span>
                    </div>
                    <p className="mt-1 leading-relaxed text-slate-600">{ev.detail}</p>
                  </div>
                </li>
              ))}
            </ol>

            {(sim.state === "CLAIMED" ||
              sim.state === "CLAIM_RECOVERED" ||
              sim.state === "RECONCILIATION_REQUIRED") && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-sky-100 bg-sky-50/70 p-3.5 text-xs text-sky-900">
                <span>
                  {sim.state === "RECONCILIATION_REQUIRED"
                    ? "Inspect the newly created OPEN reconciliation finding in Step 6."
                    : "Inspect the confirmed ledger entry in Step 6 and active session in Step 5."}
                </span>
                <button
                  type="button"
                  onClick={() => onNavigateStep(5)}
                  className="rounded-lg bg-sky-600 px-3 py-1.5 font-semibold text-white hover:bg-sky-700"
                >
                  View in Step 6
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            <p className="text-sm text-slate-600">
              Start any simulated M-Pesa scenario in the Captive Portal Simulator to watch
              WiFlow&apos;s payment and provisioning safeguards unfold step by step:
            </p>
            <ul className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {[
                {
                  title: "Idempotency Protection",
                  desc: "Idempotency-Key prevents duplicate transactions or double charges.",
                },
                {
                  title: "Separated Status & Claim Scopes",
                  desc: "Status polling never discloses hotspot credentials.",
                },
                {
                  title: "Verified Before Provisioning",
                  desc: "Hotspot access activates only after confirmed settlement and provisioning.",
                },
                {
                  title: "Safe Recovery & Reconciliation",
                  desc: "Lost claim responses recover safely; ambiguous outcomes route to reconciliation.",
                },
              ].map((item) => (
                <li
                  key={item.title}
                  className="rounded-xl border border-slate-100 bg-slate-50 p-3 text-xs"
                >
                  <p className="flex items-center gap-1.5 font-semibold text-slate-900">
                    <CheckCircle2
                      className="h-3.5 w-3.5 shrink-0 text-emerald-600"
                      aria-hidden="true"
                    />
                    {item.title}
                  </p>
                  <p className="mt-1 text-slate-600">{item.desc}</p>
                </li>
              ))}
            </ul>
            <p className="rounded-xl border border-sky-100 bg-sky-50/70 p-3 text-xs text-slate-700">
              <strong className="text-slate-900">Pesapal API 3.0 parity:</strong> The live captive
              portal also supports direct-merchant Pesapal hosted checkout using the same
              server-verified settlement, HTTPS port-443 redirect allowlist, and one-time
              credential-claim architecture.
            </p>
          </div>
        )}
      </div>
    </section>
  );
}
