import { DataTable, KpiCard, type DataTableColumn } from "@/components/ui";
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
    return new Intl.NumberFormat("en-US", { style: "currency", currency: currencyCode }).format(
      value,
    );
  } catch {
    return `${currencyCode} ${numberFormat.format(value)}`;
  }
}

const RECENT_TREND_ROWS = 7;

/**
 * KPI cards and daily trend tables for the tenant analytics overview.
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

  // Show newest-first daily revenue rows: prefer days with non-zero activity, otherwise recent window tail.
  const sortedRevenueRows = [...daily_revenue_trends].sort((a, b) => {
    const byDate = b.date.localeCompare(a.date);
    return byDate !== 0 ? byDate : a.currency_code.localeCompare(b.currency_code);
  });
  const activeRevenueRows = sortedRevenueRows.filter(
    (r) =>
      Number(r.confirmed_gross_revenue) !== 0 ||
      Number(r.refunds_total) !== 0 ||
      r.confirmed_payment_count > 0,
  );
  const displayedRevenueRows = (
    activeRevenueRows.length > 0 ? activeRevenueRows : sortedRevenueRows
  ).slice(0, RECENT_TREND_ROWS);

  const sortedActivityRows = [...daily_activity_trends].sort((a, b) =>
    b.date.localeCompare(a.date),
  );
  const displayedActivityRows = sortedActivityRows.slice(0, RECENT_TREND_ROWS);

  const latestRevenueDay = sortedRevenueRows[0];
  const latestActivityDay = sortedActivityRows[0];

  const windowNewCustomers = daily_activity_trends.reduce((acc, p) => acc + p.new_customers, 0);
  const windowActivations = daily_activity_trends.reduce(
    (acc, p) => acc + p.subscription_activations,
    0,
  );

  const revenueTrendColumns: DataTableColumn<DailyRevenuePoint>[] = [
    {
      key: "date",
      header: "Date",
      render: (r) => <span className="font-mono text-xs text-slate-700">{r.date}</span>,
    },
    {
      key: "currency",
      header: "Currency",
      render: (r) => <span className="font-mono text-xs font-medium text-slate-800">{r.currency_code}</span>,
    },
    {
      key: "gross",
      header: "Gross",
      align: "right",
      render: (r) => (
        <span className="text-slate-700">{fmtMoney(r.confirmed_gross_revenue, r.currency_code)}</span>
      ),
    },
    {
      key: "refunds",
      header: "Refunds",
      align: "right",
      render: (r) => (
        <span className="text-slate-600">{fmtMoney(r.refunds_total, r.currency_code)}</span>
      ),
    },
    {
      key: "net",
      header: "Net",
      align: "right",
      render: (r) => (
        <span className="font-semibold text-slate-900">
          {fmtMoney(r.net_revenue, r.currency_code)}
        </span>
      ),
    },
    {
      key: "payments",
      header: "Payments",
      align: "right",
      render: (r) => <span className="text-slate-700">{fmt(r.confirmed_payment_count)}</span>,
    },
  ];

  const activityTrendColumns: DataTableColumn<DailyActivityPoint>[] = [
    {
      key: "date",
      header: "Date",
      render: (a) => <span className="font-mono text-xs text-slate-700">{a.date}</span>,
    },
    {
      key: "new_customers",
      header: "New Customers",
      align: "right",
      render: (a) => <span className="font-medium text-slate-800">{fmt(a.new_customers)}</span>,
    },
    {
      key: "activations",
      header: "Activations",
      align: "right",
      render: (a) => (
        <span className="font-medium text-emerald-700">{fmt(a.subscription_activations)}</span>
      ),
    },
  ];

  return (
    <div className="space-y-4">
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

      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Daily Revenue Trend</h3>
            <p className="text-xs text-slate-500">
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
            <h3 className="text-sm font-semibold text-slate-900">Daily Activity</h3>
            <p className="text-xs text-slate-500">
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
