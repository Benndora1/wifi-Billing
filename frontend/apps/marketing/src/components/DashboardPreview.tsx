import { Activity, CreditCard, Radio, ShieldCheck, Users } from "lucide-react";

export function DashboardPreview({ compact = false }: { compact?: boolean } = {}) {
  return (
    <div
      aria-label="Illustrative WiFlow ISP Dashboard preview"
      className="overflow-hidden rounded-2xl border border-slate-700/80 bg-[#0f172a] shadow-2xl"
    >
      {/* Window chrome */}
      <div className="flex items-center justify-between border-b border-slate-800 bg-[#0b1222] px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full bg-slate-600" aria-hidden="true" />
          <span className="h-2.5 w-2.5 rounded-full bg-slate-600" aria-hidden="true" />
          <span className="h-2.5 w-2.5 rounded-full bg-slate-600" aria-hidden="true" />
          <span className="ml-2 text-xs font-medium text-slate-400">
            WiFlow ISP Console · Sample Workspace
          </span>
        </div>
        <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 text-[11px] font-medium text-sky-300">
          Illustrative Preview
        </span>
      </div>

      {/* Body */}
      <div
        className={`grid grid-cols-1 gap-4 p-5 ${
          compact ? "sm:grid-cols-2" : "sm:grid-cols-4"
        }`}
      >
        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Router Fleet</span>
            <Radio className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
          </div>
          <p className="mt-2 text-lg font-semibold text-white">Online &amp; Monitored</p>
          <p className="mt-0.5 text-[11px] text-emerald-400">MikroTik NAS + CoA Ready</p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>M-Pesa Ledger</span>
            <CreditCard className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
          </div>
          <p className="mt-2 text-lg font-semibold text-white">Immutable</p>
          <p className="mt-0.5 text-[11px] text-sky-300">Verified Daraja Settlement</p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Subscribers</span>
            <Users className="h-3.5 w-3.5 text-indigo-400" aria-hidden="true" />
          </div>
          <p className="mt-2 text-lg font-semibold text-white">Hotspot &amp; PPPoE</p>
          <p className="mt-0.5 text-[11px] text-slate-400">Auto-Provisioned via RADIUS</p>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900/80 p-3.5">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Reconciliation</span>
            <ShieldCheck className="h-3.5 w-3.5 text-amber-400" aria-hidden="true" />
          </div>
          <p className="mt-2 text-lg font-semibold text-white">Continuous</p>
          <p className="mt-0.5 text-[11px] text-amber-300">Zero Silent Discrepancies</p>
        </div>
      </div>

      {/* Activity rows */}
      <div className="border-t border-slate-800 px-5 py-4">
        <div className="flex items-center justify-between text-xs font-medium text-slate-400">
          <span className="flex items-center gap-1.5">
            <Activity className="h-3.5 w-3.5 text-sky-400" aria-hidden="true" />
            Live Operational Pipeline (Sample Flow)
          </span>
          <span className="font-mono text-[11px] text-slate-500">FORCE RLS · Tenant-Scoped</span>
        </div>
        <div className="mt-3 space-y-2 text-xs">
          {[
            {
              event: "M-Pesa STK Push Confirmed",
              detail: "Package snapshot locked → Payment ledger appended → Outbox queued",
              badge: "CONFIRMED",
              tone: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
            },
            {
              event: "FreeRADIUS Access Provisioned",
              detail: "RadCheck & MikroTik rate-limit attributes written atomically",
              badge: "ACTIVE",
              tone: "bg-sky-500/15 text-sky-300 border-sky-500/30",
            },
            {
              event: "NOC Fleet & Reconciliation Guard",
              detail: "Router health, CoA disconnects, and payment exceptions tracked in one inbox",
              badge: "MONITORED",
              tone: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
            },
          ].map((row) => (
            <div
              key={row.event}
              className="flex flex-col justify-between gap-2 rounded-lg border border-slate-800/90 bg-slate-900/60 px-3.5 py-2.5 sm:flex-row sm:items-center"
            >
              <div>
                <p className="font-medium text-slate-100">{row.event}</p>
                <p className="text-[11px] text-slate-400">{row.detail}</p>
              </div>
              <span
                className={`inline-flex w-fit shrink-0 rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${row.tone}`}
              >
                {row.badge}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
