import { KpiCard } from "@/components/ui";
import type { AnalyticsOverviewResponse } from "@/types/analytics";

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
    return new Intl.NumberFormat("en-US", { style: "currency", currency: currencyCode }).format(
      value,
    );
  } catch {
    return `${currencyCode} ${numberFormat.format(value)}`;
  }
}

/**
 * KPI cards for the tenant analytics overview. Revenue is shown per currency;
 * empty trend arrays render an explicit "no data" state.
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

  const latestRevenueDay = daily_revenue_trends[daily_revenue_trends.length - 1];
  const latestActivityDay = daily_activity_trends[daily_activity_trends.length - 1];

  return (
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

      {latestRevenueDay ? (
        <KpiCard
          title="Daily Revenue Trend"
          value={`${fmt(daily_revenue_trends.length)} data points`}
          subtitle={`Latest ${latestRevenueDay.date}`}
        />
      ) : (
        <KpiCard title="Daily Revenue Trend" value="—" subtitle="No revenue trend data" />
      )}

      {latestActivityDay ? (
        <KpiCard
          title="Daily Activity"
          value={`${fmt(daily_activity_trends.length)} days`}
          subtitle={`Latest ${latestActivityDay.date}`}
        />
      ) : (
        <KpiCard title="Daily Activity" value="—" subtitle="No activity data" />
      )}

      <KpiCard
        title="Reporting Window"
        value={`${window_start_date} → ${window_end_date}`}
        subtitle={`Generated at ${generated_at}`}
      />
    </div>
  );
}
