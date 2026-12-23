"use client";

import { useMemo, useState } from "react";

import {
  AreaTrendChart,
  DataTable,
  DonutChart,
  KpiCard,
  type DataTableColumn,
} from "@/components/ui";
import type {
  AnalyticsOverviewResponse,
  DailyActivityPoint,
  DailyRevenuePoint,
} from "@/types/analytics";

const numberFormat = new Intl.NumberFormat("en-US");

function fmt(n: number | string): string {
  const value = Number(n);
  return Number.isFinite(value) ? numberFormat.format(value) : "—";
}

/** Format a monetary amount in its own currency; never mixes or converts currencies. */
function fmtMoney(amount: number | string, currencyCode: string): string {
  const value = Number(amount);
  if (!Number.isFinite(value)) return "—";
  try {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: currencyCode,
    }).format(value);
  } catch {
    return `${currencyCode} ${numberFormat.format(value)}`;
  }
}

const RECENT_TREND_ROWS = 7;

type RevenueRange = "7d" | "30d";

/**
 * KPI cards, Revenue Overview AreaTrendChart, Subscriber Status DonutChart,
 * and daily trend tables for the tenant analytics overview.
 * Revenue is always displayed per currency and never summed across currencies.
 */
export function AnalyticsKpiCards({ data }: { data: AnalyticsOverviewResponse }) {
  const {
    customers,
    subscriptions,
    revenue_by_currency,
    payment_intents,
    open_reconciliations_count,
    daily_revenue_trends,
    daily_activity_trends,
    window_start_date,
    window_end_date,
    generated_at,
  } = data;

  const [revenueRange, setRevenueRange] = useState<RevenueRange>("30d");

  const availableCurrencies = useMemo(() => {
    const codes = new Set<string>();
    revenue_by_currency.forEach((r) => codes.add(r.currency_code));
    daily_revenue_trends.forEach((r) => codes.add(r.currency_code));
    return Array.from(codes);
  }, [revenue_by_currency, daily_revenue_trends]);

  const [selectedCurrency, setSelectedCurrency] = useState<string>(
    () => availableCurrencies[0] || data.default_currency_code || "KES"
  );

  const activeCurrency = availableCurrencies.includes(selectedCurrency)
    ? selectedCurrency
    : availableCurrencies[0] || data.default_currency_code || "KES";

  // Build chronological AreaTrendChart points for the active currency (never mixing currencies).
  const chartPoints = useMemo(() => {
    const forCurrency = daily_revenue_trends
      .filter((r) => r.currency_code === activeCurrency)
      .sort((a, b) => a.date.localeCompare(b.date));
    const sliced = revenueRange === "7d" ? forCurrency.slice(-7) : forCurrency;
    return sliced.map((r) => ({
      label: r.date.slice(5), // MM-DD
      value: Number(r.confirmed_gross_revenue) || 0,
      secondaryValue: Number(r.net_revenue) || 0,
    }));
  }, [daily_revenue_trends, activeCurrency, revenueRange]);

  // Subscriber status donut segments (authoritative counts from backend).
  const subscriberDonutSegments = useMemo(() => {
    const otherCount =
      subscriptions.pending_activation +
      subscriptions.ready_for_first_use +
      subscriptions.scheduled +
      subscriptions.revoked +
      subscriptions.cancelled;
    return [
      { key: "active", label: "Active", value: subscriptions.active, color: "#10b981" },
      { key: "suspended", label: "Suspended", value: subscriptions.suspended, color: "#f59e0b" },
      { key: "expired", label: "Expired", value: subscriptions.expired, color: "#f43f5e" },
      { key: "other", label: "Pending / Other", value: otherCount, color: "#0ea5e9" },
    ];
  }, [subscriptions]);

  // Show newest-first daily revenue rows: prefer days with non-zero activity, otherwise recent window tail.
  const sortedRevenueRows = [...daily_revenue_trends].sort((a, b) => {
    const byDate = b.date.localeCompare(a.date);
    return byDate !== 0 ? byDate : a.currency_code.localeCompare(b.currency_code);
  });
  const activeRevenueRows = sortedRevenueRows.filter(
    (r) =>
      Number(r.confirmed_gross_revenue) !== 0 ||
      Number(r.refunds_total) !== 0 ||
      r.confirmed_payment_count > 0
  );
  const displayedRevenueRows = (
    activeRevenueRows.length > 0 ? activeRevenueRows : sortedRevenueRows
  ).slice(0, RECENT_TREND_ROWS);

  const sortedActivityRows = [...daily_activity_trends].sort((a, b) =>
    b.date.localeCompare(a.date)
  );
  const displayedActivityRows = sortedActivityRows.slice(0, RECENT_TREND_ROWS);

  const latestRevenueDay = sortedRevenueRows[0];
  const latestActivityDay = sortedActivityRows[0];

  const windowNewCustomers = daily_activity_trends.reduce(
    (acc, p) => acc + p.new_customers,
    0
  );
  const windowActivations = daily_activity_trends.reduce(
    (acc, p) => acc + p.subscription_activations,
    0
  );

  const revenueTrendColumns: DataTableColumn<DailyRevenuePoint>[] = [
    {
      key: "date",
      header: "Date",
      render: (r) => <span className="font-mono text-xs text-ink-secondary">{r.date}</span>,
    },
    {
      key: "currency",
      header: "Currency",
      render: (r) => (
        <span className="font-mono text-xs font-medium text-ink-primary">
          {r.currency_code}
        </span>
      ),
    },
    {
      key: "gross",
      header: "Gross",
      align: "right",
      render: (r) => (
        <span className="text-ink-secondary">
          {fmtMoney(r.confirmed_gross_revenue, r.currency_code)}
        </span>
      ),
    },
    {
      key: "refunds",
      header: "Refunds",
      align: "right",
      render: (r) => (
        <span className="text-ink-muted">
          {fmtMoney(r.refunds_total, r.currency_code)}
        </span>
      ),
    },
    {
      key: "net",
      header: "Net",
      align: "right",
      render: (r) => (
        <span className="font-semibold text-ink-primary">
          {fmtMoney(r.net_revenue, r.currency_code)}
        </span>
      ),
    },
    {
      key: "payments",
      header: "Payments",
      align: "right",
      render: (r) => (
        <span className="text-ink-secondary">{fmt(r.confirmed_payment_count)}</span>
      ),
    },
  ];

  const activityTrendColumns: DataTableColumn<DailyActivityPoint>[] = [
    {
      key: "date",
      header: "Date",
      render: (a) => <span className="font-mono text-xs text-ink-secondary">{a.date}</span>,
    },
    {
      key: "new_customers",
      header: "New Customers",
      align: "right",
      render: (a) => (
        <span className="font-medium text-ink-primary">{fmt(a.new_customers)}</span>
      ),
    },
    {
      key: "activations",
      header: "Activations",
      align: "right",
      render: (a) => (
        <span className="font-medium text-[var(--wf-status-success-fg)]">
          {fmt(a.subscription_activations)}
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-5">
      {/* Authoritative Analytics KPI Cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          title="Customers"
          value={`${fmt(customers.total)} total`}
          subtitle={`${fmt(customers.active)} active, ${fmt(customers.suspended)} suspended, ${fmt(customers.closed)} closed`}
        />

        <KpiCard
          title="Subscriptions"
          value={`${fmt(subscriptions.total)} total`}
          subtitle={`${fmt(subscriptions.active)} active, ${fmt(subscriptions.suspended)} suspended, ${fmt(subscriptions.expired)} expired`}
        />

        <KpiCard title="Open Reconciliations" value={fmt(open_reconciliations_count)} />

        <KpiCard
          title="Payment Intents"
          value={`${fmt(payment_intents.total)} total`}
          subtitle={`${fmt(payment_intents.confirmed)} confirmed, ${fmt(payment_intents.pending_confirmation)} pending, ${fmt(payment_intents.failed)} failed`}
        />

        {revenue_by_currency.length > 0 ? (
          revenue_by_currency.map((r) => (
            <KpiCard
              key={r.currency_code}
              title={`Revenue (${r.currency_code})`}
              value={fmtMoney(r.net_revenue, r.currency_code)}
              subtitle={`Gross ${fmtMoney(r.confirmed_gross_revenue, r.currency_code)} · Refunds ${fmtMoney(r.refunds_total, r.currency_code)}`}
            />
          ))
        ) : (
          <KpiCard title="Revenue" value="—" subtitle="No revenue data" />
        )}

        <KpiCard
          title="Reporting Window"
          value={`${window_start_date} → ${window_end_date}`}
          subtitle={`Generated at ${generated_at}`}
        />
      </div>

      {/* Visual Analytics Row: Revenue Overview AreaTrendChart + Subscriber Status DonutChart */}
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-2 lg:col-span-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div
              role="group"
              aria-label="Revenue chart range"
              className="inline-flex items-center rounded-lg border border-border-subtle bg-surface-subtle p-0.5 text-xs"
            >
              <button
                type="button"
                aria-pressed={revenueRange === "7d"}
                onClick={() => setRevenueRange("7d")}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  revenueRange === "7d"
                    ? "bg-surface-card text-ink-primary shadow-xs ring-1 ring-border-subtle"
                    : "text-ink-muted hover:text-ink-primary"
                }`}
              >
                Week (7D)
              </button>
              <button
                type="button"
                aria-pressed={revenueRange === "30d"}
                onClick={() => setRevenueRange("30d")}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  revenueRange === "30d"
                    ? "bg-surface-card text-ink-primary shadow-xs ring-1 ring-border-subtle"
                    : "text-ink-muted hover:text-ink-primary"
                }`}
              >
                Month (30D)
              </button>
              <button
                type="button"
                disabled
                title="Analytics overview API currently provides a 30-day reporting window"
                className="cursor-not-allowed rounded-md px-2.5 py-1 font-medium text-ink-muted opacity-50"
              >
                Year (N/A)
              </button>
            </div>

            {availableCurrencies.length > 1 && (
              <div className="flex items-center gap-1.5">
                <label htmlFor="analytics-currency-select" className="sr-only">
                  Revenue chart currency
                </label>
                <select
                  id="analytics-currency-select"
                  aria-label="Revenue chart currency"
                  value={activeCurrency}
                  onChange={(e) => setSelectedCurrency(e.target.value)}
                  className="rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary"
                >
                  {availableCurrencies.map((code) => (
                    <option key={code} value={code}>
                      {code}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          <AreaTrendChart
            title={`Revenue Overview (${activeCurrency})`}
            subtitle={`Authoritative ${revenueRange === "7d" ? "7-day" : "30-day"} daily settlements (${window_start_date} → ${window_end_date})`}
            points={chartPoints}
            primaryLabel="Gross Revenue"
            secondaryLabel="Net Revenue"
            formatValue={(v) => fmtMoney(v, activeCurrency)}
            emptyMessage={`No daily ${activeCurrency} revenue buckets recorded in this window.`}
          />
        </div>

        <DonutChart
          title="Subscriber Status"
          subtitle="Authoritative subscription breakdown"
          segments={subscriberDonutSegments}
          centerLabel="Subscriptions"
          centerValue={fmt(subscriptions.total)}
          emptyMessage="No subscriptions recorded yet."
        />
      </div>

      {/* Daily Trend Tables */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-2">
          <div>
            <h3 className="text-sm font-semibold text-ink-primary">Daily Revenue Trend</h3>
            <p className="text-xs text-ink-muted">
              {latestRevenueDay
                ? `Per-currency daily settlements (${window_start_date} → ${window_end_date}; latest ${latestRevenueDay.date}).`
                : "Per-currency daily revenue over the 30-day reporting window."}
            </p>
          </div>
          <DataTable
            columns={revenueTrendColumns}
            rows={displayedRevenueRows}
            rowKey={(r) => `${r.date}-${r.currency_code}`}
            emptyTitle="No revenue trend data"
            emptyDescription="No daily revenue buckets were returned for this reporting window."
            caption="Daily revenue trend by currency"
          />
        </div>

        <div className="space-y-2">
          <div>
            <h3 className="text-sm font-semibold text-ink-primary">Daily Activity</h3>
            <p className="text-xs text-ink-muted">
              {latestActivityDay
                ? `30-day totals: ${fmt(windowNewCustomers)} new customers · ${fmt(windowActivations)} activations (latest ${latestActivityDay.date}).`
                : "Daily customer registrations and subscription activations over the 30-day window."}
            </p>
          </div>
          <DataTable
            columns={activityTrendColumns}
            rows={displayedActivityRows}
            rowKey={(a) => a.date}
            emptyTitle="No activity data"
            emptyDescription="No daily activity buckets were returned for this reporting window."
            caption="Daily customer and subscription activation trend"
          />
        </div>
      </div>
    </div>
  );
}
