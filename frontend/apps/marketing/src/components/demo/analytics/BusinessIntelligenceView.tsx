"use client";

import {
  AlertTriangle,
  BarChart3,
  CreditCard,
  Download,
  Radio,
  ShieldAlert,
  Ticket,
  Users,
} from "lucide-react";
import { useState } from "react";

import {
  HorizontalBreakdownList,
  RevenueTrendChart,
  RouterMetricMeters,
  SegmentedProportionBar,
} from "@/components/demo/analytics/BiCharts";
import {
  formatIllustrativeAnalyticsCsv,
  selectCustomerAnalytics,
  selectNetworkAnalytics,
  selectOperationsAnalytics,
  selectRevenueAnalytics,
  selectWorkspaceKpis,
  type AnalyticsTimeframe,
} from "@/lib/demo-analytics";
import type { DemoWorkspaceState } from "@/lib/demo-store";

interface BusinessIntelligenceViewProps {
  state: DemoWorkspaceState;
  onAnnouncement: (message: string) => void;
}

const TIMEFRAMES: { value: AnalyticsTimeframe; label: string }[] = [
  { value: "7D", label: "7D" },
  { value: "30D", label: "30D" },
  { value: "6M", label: "6M" },
];

export function BusinessIntelligenceView({
  state,
  onAnnouncement,
}: BusinessIntelligenceViewProps) {
  const [timeframe, setTimeframe] = useState<AnalyticsTimeframe>("7D");
  const [packageName, setPackageName] = useState<string>("ALL");

  // Keep package filter valid if Reset Demo removes a custom package
  const effectivePackageName =
    packageName === "ALL" || state.packages.some((p) => p.name === packageName)
      ? packageName
      : "ALL";

  const filters = { timeframe, packageName: effectivePackageName };

  const kpis = selectWorkspaceKpis(state);
  const revenue = selectRevenueAnalytics(state, filters);
  const customers = selectCustomerAnalytics(state, filters);
  const network = selectNetworkAnalytics(state);
  const ops = selectOperationsAnalytics(state);

  function handleExportCsv() {
    const csvContent = formatIllustrativeAnalyticsCsv(state, filters);
    const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `wiflow-illustrative-bi-${timeframe.toLowerCase()}.csv`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
    onAnnouncement(
      `Downloaded illustrative synthetic BI CSV report (${timeframe}, ${
        effectivePackageName === "ALL" ? "All Packages" : effectivePackageName
      }).`,
    );
  }

  return (
    <div className="mt-6 space-y-6">
      {/* Persistent Illustrative Disclosure & Filter Controls */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 space-y-1.5">
            <span className="inline-flex max-w-full items-center gap-1.5 rounded-xl bg-indigo-100 px-2.5 py-1 text-[11px] font-semibold leading-snug text-indigo-800 sm:rounded-full sm:py-0.5">
              <BarChart3 className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <span>
                Illustrative Synthetic Analytics — Derived from Your Current Sandbox Session
              </span>
            </span>
            <h1 className="text-lg font-bold text-slate-900 sm:text-xl">
              ISP Business Intelligence &amp; Operations Summary
            </h1>
            <p className="text-xs text-slate-600">
              All metrics are computed strictly in your browser from the active synthetic sandbox
              state. Prior trend buckets are immutable illustrative baselines; live changes appear
              in the current period.
            </p>
          </div>

          <button
            type="button"
            onClick={handleExportCsv}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 shadow-2xs transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
          >
            <Download className="h-3.5 w-3.5 text-sky-600" aria-hidden="true" />
            Export Illustrative CSV
          </button>
        </div>

        {/* Timeframe & Package Filters */}
        <div className="mt-4 flex flex-wrap items-end gap-4 border-t border-slate-100 pt-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
              Illustrative Timeframe
            </p>
            <div
              role="group"
              aria-label="Analytics timeframe filter"
              className="mt-1.5 inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5"
            >
              {TIMEFRAMES.map((tf) => {
                const active = timeframe === tf.value;
                return (
                  <button
                    key={tf.value}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setTimeframe(tf.value)}
                    className={`rounded-md px-3 py-1.5 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 ${
                      active
                        ? "bg-white text-sky-700 shadow-2xs"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {tf.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="w-full min-w-0 flex-1 sm:min-w-[200px] sm:max-w-xs">
            <label
              htmlFor="biPackageFilter"
              className="block text-[11px] font-semibold uppercase tracking-wider text-slate-500"
            >
              Package Filter
            </label>
            <select
              id="biPackageFilter"
              value={effectivePackageName}
              onChange={(e) => setPackageName(e.target.value)}
              className="mt-1.5 h-9 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs leading-tight text-slate-900 focus:border-sky-500 focus:outline-none focus:ring-2 focus:ring-sky-500/20"
            >
              <option value="ALL">All Packages ({state.packages.length})</option>
              {state.packages.map((pkg) => (
                <option key={pkg.id} value={pkg.name}>
                  {pkg.name} (KES {pkg.priceKes})
                </option>
              ))}
            </select>
          </div>
        </div>
      </section>

      {/* Executive KPI Strip (4 Responsive Cards) */}
      <section
        aria-label="Executive KPIs"
        className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4"
      >
        <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs sm:p-5">
          <div className="flex items-start justify-between gap-2 text-xs text-slate-500">
            <span className="min-w-0 break-words">Confirmed Revenue (KES)</span>
            <CreditCard className="h-4 w-4 shrink-0 text-emerald-600" aria-hidden="true" />
          </div>
          <p className="mt-2 break-words text-xl font-bold tabular-nums text-slate-900 sm:text-2xl">
            KES {revenue.confirmedKes.toLocaleString()}
          </p>
          <p className="mt-1 break-words text-xs text-slate-500">
            {revenue.confirmedCount} confirmed settlement(s)
            {revenue.liveDeltaKes > 0 && !revenue.isPackageFiltered
              ? ` · +KES ${revenue.liveDeltaKes.toLocaleString()} live`
              : ""}
          </p>
        </div>

        <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs sm:p-5">
          <div className="flex items-start justify-between gap-2 text-xs text-slate-500">
            <span className="min-w-0 break-words">Reconciliation Exposure</span>
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
          </div>
          <p className="mt-2 break-words text-xl font-bold tabular-nums text-slate-900 sm:text-2xl">
            KES {revenue.reconciliationExposureKes.toLocaleString()}
          </p>
          <p className="mt-1 break-words text-xs text-slate-500">
            {ops.findings.open} open finding(s) · excluded from revenue
          </p>
        </div>

        <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs sm:p-5">
          <div className="flex items-start justify-between gap-2 text-xs text-slate-500">
            <span className="min-w-0 break-words">Active Customers</span>
            <Users className="h-4 w-4 shrink-0 text-sky-600" aria-hidden="true" />
          </div>
          <p className="mt-2 break-words text-xl font-bold tabular-nums text-slate-900 sm:text-2xl">
            {customers.activeCustomers}
          </p>
          <p className="mt-1 break-words text-xs text-slate-500">
            {customers.totalCustomers} total · {customers.suspendedCustomers} suspended
          </p>
        </div>

        <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs sm:p-5">
          <div className="flex items-start justify-between gap-2 text-xs text-slate-500">
            <span className="min-w-0 break-words">Fleet &amp; NOC Status</span>
            <Radio className="h-4 w-4 shrink-0 text-indigo-600" aria-hidden="true" />
          </div>
          <p className="mt-2 break-words text-xl font-bold tabular-nums text-slate-900 sm:text-2xl">
            {network.onlineRouters}/{network.totalRouters} Online
          </p>
          <p className="mt-1 break-words text-xs text-slate-500">
            {network.totalActiveSessions} sessions · {ops.incidents.activeCount} active incident(s)
          </p>
        </div>
      </section>

      {/* Revenue Analytics Row */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-bold text-slate-900">
                Illustrative Revenue Trend ({timeframe})
              </h2>
              <p className="text-xs text-slate-500">
                Immutable illustrative baseline plus live confirmed sandbox delta
              </p>
            </div>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-600">
              CONFIRMED Only
            </span>
          </div>

          <div className="mt-4">
            {revenue.isPackageFiltered ? (
              <div className="rounded-xl border border-sky-100 bg-sky-50/70 p-4 text-xs text-sky-900">
                <p className="font-semibold">
                  Package filter active: {revenue.packageFilter}
                </p>
                <p className="mt-1 leading-relaxed text-sky-800">
                  Historical illustrative trend baselines apply to all packages combined and are not
                  fabricated per package. Confirmed synthetic revenue for{" "}
                  <strong>{revenue.packageFilter}</strong> in the current session is{" "}
                  <strong className="font-mono">
                    KES {revenue.confirmedKes.toLocaleString()}
                  </strong>{" "}
                  across {revenue.confirmedCount} confirmed payment(s).
                </p>
              </div>
            ) : (
              <RevenueTrendChart points={revenue.trendSeries} timeframeLabel={timeframe} />
            )}
          </div>

          {/* Payment Outcome Distribution */}
          <div className="mt-5 border-t border-slate-100 pt-4">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-600">
                Simulated Payment Outcomes (Non-Revenue Failures Excluded)
              </h3>
              <span className="text-[11px] text-slate-500">
                Session failed attempts:{" "}
                <strong className="tabular-nums text-slate-900">
                  {kpis.failedPaymentAttempts}
                </strong>
              </span>
            </div>
            <SegmentedProportionBar
              ariaLabel="Simulated payment outcome breakdown"
              emptyText="No simulated payments recorded for the selected package."
              segments={[
                {
                  label: "Confirmed",
                  count: revenue.paymentOutcomes.confirmed,
                  colorClass: "bg-emerald-500",
                  dotClass: "bg-emerald-500",
                },
                {
                  label: "Reconciliation Required",
                  count: revenue.paymentOutcomes.reconciliationRequired,
                  colorClass: "bg-amber-500",
                  dotClass: "bg-amber-500",
                },
                {
                  label: "Failed Attempts",
                  count: revenue.paymentOutcomes.failedAttempts,
                  colorClass: "bg-rose-500",
                  dotClass: "bg-rose-500",
                },
              ]}
            />
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-5">
          <h2 className="text-base font-bold text-slate-900">Package Revenue Breakdown</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Derived strictly from confirmed payments (package creation adds KES 0)
          </p>
          <div className="mt-4">
            <HorizontalBreakdownList
              ariaLabel="Confirmed revenue by Wi-Fi package"
              emptyText="No confirmed payments match the active package filter."
              items={revenue.packageBreakdown.map((row) => ({
                label: row.packageName,
                value: row.confirmedKes,
                valueLabel: `KES ${row.confirmedKes.toLocaleString()}`,
                subLabel: `${row.confirmedCount} confirmed payment(s)`,
                sharePct: row.sharePct,
                tone: "emerald",
              }))}
            />
          </div>
        </div>
      </section>

      {/* Customer & Voucher Analytics Row */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-6">
          <div className="flex items-center gap-2">
            <Users className="h-4 w-4 text-sky-600" aria-hidden="true" />
            <h2 className="text-base font-bold text-slate-900">
              Customer Accounts &amp; Package Mix
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Account status snapshot (suspended accounts are not labeled as churn)
          </p>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Active</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-emerald-700">
                {customers.activeCustomers}
              </p>
            </div>
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Suspended</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-amber-700">
                {customers.suspendedCustomers}
              </p>
            </div>
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Registered</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-slate-900">
                {customers.registeredCustomers}
              </p>
            </div>
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Guest</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-sky-700">
                {customers.guestCustomers}
              </p>
            </div>
          </div>

          <div className="mt-4">
            <HorizontalBreakdownList
              ariaLabel="Active customer package distribution"
              emptyText="No customer accounts match the active package filter."
              items={customers.packageDistribution.map((row) => ({
                label: row.packageName,
                value: row.activeCount,
                valueLabel: `${row.activeCount} active`,
                subLabel: `${row.totalCount} total account(s) assigned`,
                sharePct: row.sharePct,
                tone: "sky",
              }))}
            />
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-6">
          <div className="flex items-center gap-2">
            <Ticket className="h-4 w-4 text-indigo-600" aria-hidden="true" />
            <h2 className="text-base font-bold text-slate-900">Prepaid Voucher Lifecycle</h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Tracked separately from M-Pesa settlements and registered customer counts
          </p>

          <div className="mt-4">
            <SegmentedProportionBar
              ariaLabel="Voucher lifecycle status distribution"
              emptyText="No synthetic vouchers match the active package filter."
              segments={[
                {
                  label: "Available",
                  count: customers.vouchers.available,
                  colorClass: "bg-emerald-500",
                  dotClass: "bg-emerald-500",
                },
                {
                  label: "Redeemed",
                  count: customers.vouchers.redeemed,
                  colorClass: "bg-sky-600",
                  dotClass: "bg-sky-600",
                },
                {
                  label: "Revoked",
                  count: customers.vouchers.revoked,
                  colorClass: "bg-rose-500",
                  dotClass: "bg-rose-500",
                },
              ]}
            />
          </div>

          <div className="mt-5 rounded-xl border border-slate-100 bg-slate-50 p-4 text-xs">
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-700">Total Vouchers in Scope</span>
              <span className="tabular-nums font-bold text-slate-900">
                {customers.vouchers.total}
              </span>
            </div>
            <div className="mt-2 flex items-center justify-between">
              <span className="text-slate-600">Redemption Ratio</span>
              <span className="tabular-nums font-semibold text-sky-700">
                {customers.vouchers.redemptionRatePct}%
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* Network Fleet Snapshot & Operations / NOC Row */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="flex items-center gap-2">
                <Radio className="h-4 w-4 text-sky-600" aria-hidden="true" />
                <h2 className="text-base font-bold text-slate-900">
                  Network Fleet Current Snapshot
                </h2>
              </div>
              <p className="mt-0.5 text-xs text-slate-500">
                Point-in-time synthetic telemetry ({network.lastPollLabel}) — no manufactured uptime
                % or throughput
              </p>
            </div>
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-semibold text-slate-600">
              Current Snapshot
            </span>
          </div>

          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Online</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-emerald-700">
                {network.onlineRouters}
              </p>
            </div>
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Degraded</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-amber-700">
                {network.degradedRouters}
              </p>
            </div>
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Avg CPU</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-slate-900">
                {network.avgCpuPct}%
              </p>
            </div>
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-3">
              <p className="text-[11px] text-slate-500">Avg Latency</p>
              <p className="mt-1 text-lg font-bold tabular-nums text-slate-900">
                {network.avgLatencyMs} ms
              </p>
            </div>
          </div>

          <div className="mt-4">
            <RouterMetricMeters routers={network.routers} />
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs lg:col-span-5">
          <div className="flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 text-amber-600" aria-hidden="true" />
            <h2 className="text-base font-bold text-slate-900">Operations &amp; NOC Summary</h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Synchronized directly with Step 6 incidents and reconciliation findings
          </p>

          <div className="mt-4 space-y-4">
            <div className="rounded-xl border border-slate-100 bg-slate-50 p-4 text-xs">
              <p className="font-bold text-slate-900">NOC Incidents ({ops.incidents.total})</p>
              <div className="mt-2.5 grid grid-cols-2 gap-2">
                <div className="flex justify-between rounded-lg bg-white px-2.5 py-1.5 ring-1 ring-slate-200/70">
                  <span className="text-slate-600">Open</span>
                  <span className="tabular-nums font-bold text-rose-700">{ops.incidents.open}</span>
                </div>
                <div className="flex justify-between rounded-lg bg-white px-2.5 py-1.5 ring-1 ring-slate-200/70">
                  <span className="text-slate-600">Acknowledged</span>
                  <span className="tabular-nums font-bold text-amber-700">
                    {ops.incidents.acknowledged}
                  </span>
                </div>
                <div className="flex justify-between rounded-lg bg-white px-2.5 py-1.5 ring-1 ring-slate-200/70">
                  <span className="text-slate-600">Suppressed</span>
                  <span className="tabular-nums font-bold text-slate-700">
                    {ops.incidents.suppressed}
                  </span>
                </div>
                <div className="flex justify-between rounded-lg bg-white px-2.5 py-1.5 ring-1 ring-slate-200/70">
                  <span className="text-slate-600">Resolved</span>
                  <span className="tabular-nums font-bold text-emerald-700">
                    {ops.incidents.resolved}
                  </span>
                </div>
              </div>
              <p className="mt-2.5 text-[11px] text-slate-500">
                Severity mix: {ops.incidents.bySeverity.CRITICAL} Critical ·{" "}
                {ops.incidents.bySeverity.HIGH} High · {ops.incidents.bySeverity.MEDIUM} Medium
              </p>
            </div>

            <div className="rounded-xl border border-slate-100 bg-slate-50 p-4 text-xs">
              <p className="font-bold text-slate-900">
                Reconciliation Queue ({ops.findings.total})
              </p>
              <div className="mt-2.5 grid grid-cols-2 gap-2">
                <div className="flex justify-between rounded-lg bg-white px-2.5 py-1.5 ring-1 ring-slate-200/70">
                  <span className="text-slate-600">Open Findings</span>
                  <span className="tabular-nums font-bold text-amber-700">{ops.findings.open}</span>
                </div>
                <div className="flex justify-between rounded-lg bg-white px-2.5 py-1.5 ring-1 ring-slate-200/70">
                  <span className="text-slate-600">Resolved</span>
                  <span className="tabular-nums font-bold text-emerald-700">
                    {ops.findings.resolved}
                  </span>
                </div>
              </div>
              <p className="mt-2.5 text-[11px] text-slate-600">
                Unconfirmed exposure:{" "}
                <strong className="font-mono text-slate-900">
                  KES {ops.findings.exposureKes.toLocaleString()}
                </strong>{" "}
                ({ops.findings.bySeverity.HIGH} High · {ops.findings.bySeverity.MEDIUM} Medium)
              </p>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
