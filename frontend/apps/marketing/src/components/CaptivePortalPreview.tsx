"use client";

import { CreditCard, Smartphone, Ticket, Wifi } from "lucide-react";
import { useState } from "react";

const PREVIEW_PACKAGES = [
  { id: "hourly", name: "Hourly Pass", spec: "1 hr · ↓ 10 Mbps / ↑ 5 Mbps" },
  { id: "daily", name: "Daily Unlimited", spec: "24 hrs · Fair Usage Policy" },
  { id: "weekly", name: "Weekly Family", spec: "7 days · 2 devices · High speed" },
] as const;

export function CaptivePortalPreview() {
  const [mode, setMode] = useState<"mpesa" | "pesapal" | "voucher">("mpesa");
  const [selectedPkgId, setSelectedPkgId] = useState<string>("hourly");

  return (
    <div className="mx-auto w-full max-w-sm rounded-[2rem] border-4 border-slate-900 bg-slate-50 p-4 shadow-xl">
      <div className="mb-3 flex items-center justify-between px-1 text-[11px] text-slate-500">
        <span className="font-medium">Hotspot Sign-In</span>
        <span className="rounded-full bg-sky-100 px-2 py-0.5 font-semibold text-sky-700">
          Illustrative Preview
        </span>
      </div>

      <div className="rounded-xl bg-sky-700 p-4 text-white">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-white/15">
            <Wifi className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <p className="text-sm font-semibold">Your ISP Brand</p>
            <p className="text-[11px] text-sky-100">Fast, reliable neighborhood Wi-Fi</p>
          </div>
        </div>
      </div>

      <div
        role="group"
        aria-label="Preview payment method"
        className="mt-3 grid grid-cols-3 gap-1 rounded-lg bg-slate-200/80 p-1 text-xs font-semibold"
      >
        <button
          type="button"
          aria-pressed={mode === "mpesa"}
          onClick={() => setMode("mpesa")}
          className={`flex min-h-[44px] items-center justify-center gap-1 rounded-md py-1.5 transition ${
            mode === "mpesa" ? "bg-white text-slate-900 shadow-xs" : "text-slate-600"
          }`}
        >
          <Smartphone className="h-3.5 w-3.5" aria-hidden="true" />
          M-Pesa
        </button>
        <button
          type="button"
          aria-pressed={mode === "pesapal"}
          onClick={() => setMode("pesapal")}
          className={`flex min-h-[44px] items-center justify-center gap-1 rounded-md py-1.5 transition ${
            mode === "pesapal" ? "bg-white text-slate-900 shadow-xs" : "text-slate-600"
          }`}
        >
          <CreditCard className="h-3.5 w-3.5" aria-hidden="true" />
          Pesapal
        </button>
        <button
          type="button"
          aria-pressed={mode === "voucher"}
          onClick={() => setMode("voucher")}
          className={`flex min-h-[44px] items-center justify-center gap-1 rounded-md py-1.5 transition ${
            mode === "voucher" ? "bg-white text-slate-900 shadow-xs" : "text-slate-600"
          }`}
        >
          <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
          Voucher
        </button>
      </div>

      {mode !== "voucher" ? (
        <div className="mt-3 space-y-2.5">
          <div role="radiogroup" aria-label="Sample Wi-Fi packages" className="space-y-2">
            {PREVIEW_PACKAGES.map((pkg) => {
              const selected = pkg.id === selectedPkgId;
              return (
                <button
                  key={pkg.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => setSelectedPkgId(pkg.id)}
                  className={`w-full rounded-lg border p-2.5 text-left transition ${
                    selected
                      ? "border-sky-600 bg-sky-50/70 ring-1 ring-sky-600"
                      : "border-slate-200 bg-white hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-slate-900">{pkg.name}</span>
                    <span className="font-mono text-[11px] text-sky-700">ISP Price</span>
                  </div>
                  <p className="mt-0.5 text-[11px] text-slate-600">{pkg.spec}</p>
                </button>
              );
            })}
          </div>
          <div className="rounded-lg bg-sky-700 py-2 text-center text-xs font-semibold text-white">
            {mode === "pesapal" ? "Continue to Pesapal Hosted Checkout" : "Pay with M-Pesa STK Push"}
          </div>
        </div>
      ) : (
        <div className="mt-3 space-y-3 rounded-lg border border-slate-200 bg-white p-3.5">
          <div>
            <p className="text-[11px] font-medium text-slate-600">Voucher Code</p>
            <div className="mt-1 rounded-md border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-xs text-slate-500">
              WF-XXXX-XXXX
            </div>
          </div>
          <div className="rounded-lg bg-sky-700 py-2 text-center text-xs font-semibold text-white">
            Redeem &amp; Connect
          </div>
        </div>
      )}
    </div>
  );
}
