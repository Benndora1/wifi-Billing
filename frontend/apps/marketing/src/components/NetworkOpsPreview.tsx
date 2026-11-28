import { AlertOctagon, Bell, Radio, RefreshCw, ShieldAlert } from "lucide-react";

export function NetworkOpsPreview() {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-sky-600">
            NOC &amp; Operations Console
          </p>
          <h3 className="mt-0.5 text-base font-semibold text-slate-900">
            Fleet Health, Reconciliation &amp; Alerting
          </h3>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-medium text-slate-600">
          Illustrative Preview
        </span>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
        {[
          {
            icon: Radio,
            title: "MikroTik Router Fleet",
            desc: "Track site-level router status, CPU/memory/latency pressure, NAS sync, and active RADIUS sessions.",
            tone: "text-emerald-600 bg-emerald-50",
          },
          {
            icon: RefreshCw,
            title: "Automated Reconciliation",
            desc: "Detect payment-to-subscription drift, orphaned sessions, and stuck jobs with guarded replay approvals.",
            tone: "text-sky-600 bg-sky-50",
          },
          {
            icon: AlertOctagon,
            title: "Incident Lifecycle & SLA",
            desc: "Acknowledge, investigate, suppress maintenance windows, and resolve operational incidents with audit trails.",
            tone: "text-amber-600 bg-amber-50",
          },
          {
            icon: Bell,
            title: "Multi-Channel NOC Alerts",
            desc: "Route critical alerts to signed webhooks, SMTP email, and the shared in-app NOC inbox with storm suppression.",
            tone: "text-indigo-600 bg-indigo-50",
          },
        ].map((item) => {
          const Icon = item.icon;
          return (
            <div key={item.title} className="rounded-xl border border-slate-100 bg-slate-50/70 p-4">
              <span className={`inline-flex rounded-lg p-2 ${item.tone}`}>
                <Icon className="h-4 w-4" aria-hidden="true" />
              </span>
              <h4 className="mt-3 text-sm font-semibold text-slate-900">{item.title}</h4>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">{item.desc}</p>
            </div>
          );
        })}
      </div>

      <div className="mt-4 flex items-center gap-2 rounded-lg border border-sky-100 bg-sky-50/70 px-3.5 py-2.5 text-xs text-sky-900">
        <ShieldAlert className="h-4 w-4 shrink-0 text-sky-600" aria-hidden="true" />
        <span>
          Protected by fail-closed PostgreSQL Row-Level Security so each ISP tenant sees only its
          own routers, payments, and incidents.
        </span>
      </div>
    </div>
  );
}
