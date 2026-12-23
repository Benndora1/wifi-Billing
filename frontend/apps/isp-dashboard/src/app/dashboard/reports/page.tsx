"use client";

import type { NetworkFleetSummary, ReconciliationSummary } from "@wiflow/types";
import { BarChart3, Download, RefreshCw, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  AreaTrendChart,
  DataTable,
  DonutChart,
  ErrorBanner,
  KpiCard,
  PageHeader,
  PermissionGate,
  StatusBadge,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { fetchAnalyticsOverview } from "@/lib/api/analytics";
import { apiRequest } from "@/lib/api-client";
import type { AnalyticsOverviewResponse, CurrencyRevenueSummary } from "@/types/analytics";

interface AnalyticsCapabilityRow {
  id: string;
  metric: string;
  source: string;
  status: "LIVE" | "NEEDS_AGGREGATION" | "DEFERRED_M11_7_6";
  notes: string;
}

const CAPABILITY_ROWS: AnalyticsCapabilityRow[] = [
  {
    id: "routers",
    metric: "Router Fleet Availability & Site Health",
    source: "GET /api/v1/ops/network/summary",
    status: "LIVE",
    notes: "Live on Executive Overview via SQL aggregation.",
  },
  {
    id: "sessions",
    metric: "Active Network Sessions & Stale Sessions",
    source: "GET /api/v1/ops/network/summary",
    status: "LIVE",
    notes: "Live on Executive Overview via SQL count.",
  },
  {
    id: "reconciliation",
    metric: "Pending Reconciliation Findings by Severity",
    source: "GET /api/v1/ops/reconciliation/summary",
    status: "LIVE",
    notes: "Live on Executive Overview via SQL aggregation.",
  },
  {
    id: "jobs",
    metric: "Provisioning Jobs & Recovery Health",
    source: "GET /api/v1/ops/jobs/summary, /ops/recovery/summary",
    status: "LIVE",
    notes: "Live on Executive Overview.",
  },
  {
    id: "subscribers",
    metric: "Total / Active / Suspended / Expired Subscribers",
    source: "GET /api/v1/analytics/overview",
    status: "LIVE",
    notes: "Live on Executive Overview via tenant-scoped SQL aggregation (requires payments.read).",
  },
  {
    id: "revenue",
    metric: "M-Pesa Revenue Summaries & 30-Day Trends",
    source: "GET /api/v1/analytics/overview",
    status: "LIVE",
    notes:
      "Live on Executive Overview via per-currency SQL aggregation and 30-day daily trends (requires payments.read).",
  },
  {
    id: "incidents",
    metric: "Active Operational Incidents & NOC Alerts",
    source: "GET /api/v1/ops/incidents, /ops/alerts/inbox",
    status: "LIVE",
    notes: "Live on Executive Overview and Incidents & NOC page.",
  },
];

function toNumber(val: number | string): number {
  const n = typeof val === "number" ? val : Number(val);
  return Number.isFinite(n) ? n : 0;
}

function formatMoney(currency: string, val: number | string): string {
  const num = toNumber(val);
  return `${currency} ${num.toLocaleString("en-KE", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

/**
 * RFC-4180 CSV cell escaping with spreadsheet formula-injection guard.
 */
function csvCell(value: string | number): string {
  const raw = String(value);
  const guarded = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
  if (/[",\r\n]/.test(guarded)) {
    return `"${guarded.replaceAll('"', '""')}"`;
  }
  return guarded;
}

function triggerCsvDownload(filename: string, headers: string[], rows: Array<Array<string | number>>) {
  const lines = [
    headers.map(csvCell).join(","),
    ...rows.map((r) => r.map(csvCell).join(",")),
  ];
  const blob = new Blob([lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export default function ReportsPage() {
  const { auth, hasPermission } = useAuth();
  const activeTenantId = auth?.active_tenant_id ?? null;
  const canReadPayments = hasPermission("payments.read");
  const canReadOps = hasPermission("ops.read");

  const [analytics, setAnalytics] = useState<AnalyticsOverviewResponse | null>(null);
  const [networkSummary, setNetworkSummary] = useState<NetworkFleetSummary | null>(null);
  const [reconSummary, setReconSummary] = useState<ReconciliationSummary | null>(null);
  const [loading, setLoading] = useState(Boolean(activeTenantId && (canReadPayments || canReadOps)));
  const [error, setError] = useState<string | null>(null);
  const [selectedCurrency, setSelectedCurrency] = useState<string | null>(null);

  const reqSeqRef = useRef(0);

  const loadReports = useCallback(async () => {
    if (!activeTenantId || (!canReadPayments && !canReadOps)) {
      setLoading(false);
      return;
    }
    const seq = ++reqSeqRef.current;
    setLoading(true);
    setError(null);

    const [analyticsRes, netRes, reconRes] = await Promise.all([
      canReadPayments ? fetchAnalyticsOverview() : Promise.resolve(null),
      canReadOps
        ? apiRequest<NetworkFleetSummary>("/api/v1/ops/network/summary")
        : Promise.resolve(null),
      canReadOps
        ? apiRequest<ReconciliationSummary>("/api/v1/ops/reconciliation/summary")
        : Promise.resolve(null),
    ]);

    if (seq !== reqSeqRef.current) return;
    setLoading(false);

    const errs: string[] = [];
    if (analyticsRes) {
      if (analyticsRes.ok && analyticsRes.data) setAnalytics(analyticsRes.data);
      else if (analyticsRes.error) errs.push(analyticsRes.error);
    }
    if (netRes) {
      if (netRes.ok && netRes.data) setNetworkSummary(netRes.data);
      else if (netRes.error) errs.push(netRes.error);
    }
    if (reconRes) {
      if (reconRes.ok && reconRes.data) setReconSummary(reconRes.data);
      else if (reconRes.error) errs.push(reconRes.error);
    }
    if (errs.length > 0) setError(errs.join(" · "));
  }, [activeTenantId, canReadPayments, canReadOps]);

  useEffect(() => {
    if (!activeTenantId || (!canReadPayments && !canReadOps)) return;
    const seq = ++reqSeqRef.current;
    let active = true;

    async function init() {
      const [analyticsRes, netRes, reconRes] = await Promise.all([
        canReadPayments ? fetchAnalyticsOverview() : Promise.resolve(null),
        canReadOps
          ? apiRequest<NetworkFleetSummary>("/api/v1/ops/network/summary")
          : Promise.resolve(null),
        canReadOps
          ? apiRequest<ReconciliationSummary>("/api/v1/ops/reconciliation/summary")
          : Promise.resolve(null),
      ]);
      if (!active || seq !== reqSeqRef.current) return;
      setLoading(false);
      const errs: string[] = [];
      if (analyticsRes) {
        if (analyticsRes.ok && analyticsRes.data) setAnalytics(analyticsRes.data);
        else if (analyticsRes.error) errs.push(analyticsRes.error);
      }
      if (netRes) {
        if (netRes.ok && netRes.data) setNetworkSummary(netRes.data);
        else if (netRes.error) errs.push(netRes.error);
      }
      if (reconRes) {
        if (reconRes.ok && reconRes.data) setReconSummary(reconRes.data);
        else if (reconRes.error) errs.push(reconRes.error);
      }
      if (errs.length > 0) setError(errs.join(" · "));
    }

    void init();
    return () => {
      active = false;
    };
  }, [activeTenantId, canReadPayments, canReadOps]);

  const currencies = useMemo(
    () => (analytics?.revenue_by_currency ?? []).map((r) => r.currency_code),
    [analytics]
  );

  const effectiveCurrency = useMemo(() => {
    if (selectedCurrency && currencies.includes(selectedCurrency)) return selectedCurrency;
    if (analytics?.default_currency_code && currencies.includes(analytics.default_currency_code)) {
      return analytics.default_currency_code;
    }
    return currencies[0] ?? analytics?.default_currency_code ?? null;
  }, [selectedCurrency, currencies, analytics]);

  const activeCurrencySummary = useMemo(
    () =>
      analytics?.revenue_by_currency.find((r) => r.currency_code === effectiveCurrency) ?? null,
    [analytics, effectiveCurrency]
  );

  const revenueTrendPoints = useMemo(() => {
    if (!analytics || !effectiveCurrency) return [];
    return analytics.daily_revenue_trends
      .filter((pt) => pt.currency_code === effectiveCurrency)
      .map((pt) => ({
        label: pt.date.slice(5),
        value: toNumber(pt.net_revenue),
      }));
  }, [analytics, effectiveCurrency]);

  const subscriberSegments = useMemo(() => {
    if (!analytics) return [];
    const s = analytics.subscriptions;
    return [
      { key: "active", label: "Active", value: s.active, color: "var(--status-success, #10b981)" },
      { key: "expired", label: "Expired", value: s.expired, color: "var(--status-warning, #f59e0b)" },
      { key: "suspended", label: "Suspended", value: s.suspended, color: "var(--status-danger, #ef4444)" },
      {
        key: "pending",
        label: "Pending / Scheduled",
        value: s.pending_activation + s.ready_for_first_use + s.scheduled,
        color: "var(--chart-2, #0284c7)",
      },
    ];
  }, [analytics]);

  function handleExportRevenueCsv() {
    if (!analytics) return;
    const rows = analytics.daily_revenue_trends.map((pt) => [
      pt.date,
      pt.currency_code,
      String(pt.confirmed_gross_revenue),
      String(pt.refunds_total),
      String(pt.net_revenue),
      pt.confirmed_payment_count,
    ]);
    triggerCsvDownload(
      `wiflow-revenue-report-${analytics.window_start_date}-to-${analytics.window_end_date}.csv`,
      [
        "date",
        "currency_code",
        "confirmed_gross_revenue",
        "refunds_total",
        "net_revenue",
        "confirmed_payment_count",
      ],
      rows
    );
  }

  function handleExportActivityCsv() {
    if (!analytics) return;
    const rows = analytics.daily_activity_trends.map((pt) => [
      pt.date,
      pt.new_customers,
      pt.subscription_activations,
    ]);
    triggerCsvDownload(
      `wiflow-activity-report-${analytics.window_start_date}-to-${analytics.window_end_date}.csv`,
      ["date", "new_customers", "subscription_activations"],
      rows
    );
  }

  const currencyColumns: DataTableColumn<CurrencyRevenueSummary>[] = [
    {
      key: "currency",
      header: "Currency",
      render: (r) => <StatusBadge label={r.currency_code} tone="info" />,
    },
    {
      key: "gross",
      header: "Confirmed Gross",
      align: "right",
      render: (r) => (
        <span className="font-mono text-xs text-foreground">
          {formatMoney(r.currency_code, r.confirmed_gross_revenue)}
        </span>
      ),
    },
    {
      key: "refunds",
      header: "Refunds",
      align: "right",
      render: (r) => (
        <span className="font-mono text-xs text-muted-foreground">
          {formatMoney(r.currency_code, r.refunds_total)} ({r.refund_count})
        </span>
      ),
    },
    {
      key: "net",
      header: "Net Revenue",
      align: "right",
      render: (r) => (
        <span className="font-mono text-xs font-semibold text-foreground">
          {formatMoney(r.currency_code, r.net_revenue)}
        </span>
      ),
    },
    {
      key: "count",
      header: "Payments",
      align: "center",
      render: (r) => <span className="font-mono text-xs">{r.confirmed_payment_count}</span>,
    },
  ];

  const capabilityColumns: DataTableColumn<AnalyticsCapabilityRow>[] = [
    {
      key: "metric",
      header: "Executive Metric",
      render: (row) => <span className="font-medium text-foreground">{row.metric}</span>,
    },
    {
      key: "status",
      header: "Integration Status",
      render: (row) => (
        <StatusBadge
          label={
            row.status === "LIVE"
              ? "Live"
              : row.status === "NEEDS_AGGREGATION"
                ? "Needs Backend Aggregation"
                : "Deferred (M11.7.6)"
          }
          tone={
            row.status === "LIVE"
              ? "success"
              : row.status === "NEEDS_AGGREGATION"
                ? "warning"
                : "info"
          }
          dot
        />
      ),
    },
    {
      key: "source",
      header: "Backend Source",
      render: (row) => <span className="font-mono text-xs text-muted-foreground">{row.source}</span>,
    },
    {
      key: "notes",
      header: "Notes",
      render: (row) => <span className="text-xs text-muted-foreground">{row.notes}</span>,
    },
  ];

  return (
    <PermissionGate anyOf={["ops.read", "payments.read", "tenants.read"]} showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Analytics & Reporting"
          title="Reports & Operational Analytics"
          description="Authoritative tenant-scoped revenue, subscriber, and operational health reports backed by SQL aggregation endpoints."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge
                icon={<BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />}
                label="Zero Manufactured Metrics"
                tone="info"
              />
              {(canReadPayments || canReadOps) && activeTenantId && (
                <button
                  type="button"
                  onClick={() => void loadReports()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  Refresh
                </button>
              )}
              {canReadPayments && analytics && (
                <>
                  <button
                    type="button"
                    onClick={handleExportRevenueCsv}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    Export Revenue CSV
                  </button>
                  <button
                    type="button"
                    onClick={handleExportActivityCsv}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
                  >
                    <Download className="h-3.5 w-3.5" aria-hidden="true" />
                    Export Activity CSV
                  </button>
                </>
              )}
            </div>
          }
        />

        {error && <ErrorBanner message={error} onRetry={() => void loadReports()} />}

        {/* Financial & Revenue Report (payments.read) */}
        {canReadPayments && (
          <section className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-foreground">
                  Revenue & Settlement Summary
                </h2>
                <p className="text-xs text-muted-foreground">
                  {analytics
                    ? `30-day authoritative window: ${analytics.window_start_date} to ${analytics.window_end_date} (${analytics.timezone}). Currencies are strictly separated.`
                    : "Per-currency SQL revenue aggregation from settled payment ledgers."}
                </p>
              </div>
              {currencies.length > 1 && (
                <div className="flex items-center gap-1.5" role="group" aria-label="Select report currency">
                  {currencies.map((code) => (
                    <button
                      key={code}
                      type="button"
                      onClick={() => setSelectedCurrency(code)}
                      className={`rounded-lg border px-2.5 py-1 text-xs font-medium transition-colors ${
                        effectiveCurrency === code
                          ? "border-primary bg-primary text-primary-foreground"
                          : "border-border bg-card text-foreground hover:bg-muted"
                      }`}
                    >
                      {code}
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <KpiCard
                title={`Net Revenue${effectiveCurrency ? ` (${effectiveCurrency})` : ""}`}
                value={
                  activeCurrencySummary
                    ? formatMoney(activeCurrencySummary.currency_code, activeCurrencySummary.net_revenue)
                    : "—"
                }
                subtitle={
                  activeCurrencySummary
                    ? `${activeCurrencySummary.confirmed_payment_count} confirmed payments`
                    : "No settled revenue in window"
                }
                loading={loading}
              />
              <KpiCard
                title={`Gross Revenue${effectiveCurrency ? ` (${effectiveCurrency})` : ""}`}
                value={
                  activeCurrencySummary
                    ? formatMoney(
                        activeCurrencySummary.currency_code,
                        activeCurrencySummary.confirmed_gross_revenue
                      )
                    : "—"
                }
                subtitle={
                  activeCurrencySummary
                    ? `Refunds: ${formatMoney(activeCurrencySummary.currency_code, activeCurrencySummary.refunds_total)}`
                    : undefined
                }
                loading={loading}
              />
              <KpiCard
                title="Active Subscriptions"
                value={analytics ? analytics.subscriptions.active : "—"}
                subtitle={
                  analytics
                    ? `${analytics.subscriptions.total} total · ${analytics.subscriptions.expired} expired`
                    : undefined
                }
                loading={loading}
              />
              <KpiCard
                title="Registered Customers"
                value={analytics ? analytics.customers.total : "—"}
                subtitle={
                  analytics
                    ? `${analytics.customers.active} active · ${analytics.customers.guest} guest`
                    : undefined
                }
                loading={loading}
              />
            </div>

            <div className="grid gap-4 lg:grid-cols-3">
              <div className="lg:col-span-2">
                <AreaTrendChart
                  title={`30-Day Net Revenue Trend${effectiveCurrency ? ` (${effectiveCurrency})` : ""}`}
                  subtitle={`Daily net settled revenue in ${effectiveCurrency || "selected currency"}`}
                  points={revenueTrendPoints}
                  primaryLabel="Net Revenue"
                  loading={loading}
                  emptyMessage="No settled revenue trend points in the current 30-day window."
                  formatValue={(v) =>
                    effectiveCurrency ? formatMoney(effectiveCurrency, v) : String(v)
                  }
                />
              </div>

              <DonutChart
                title="Subscription Status Breakdown"
                subtitle="Current tenant subscription distribution"
                segments={subscriberSegments}
                centerValue={analytics ? String(analytics.subscriptions.total) : "—"}
                centerLabel="Subscriptions"
                loading={loading}
              />
            </div>

            {analytics && analytics.revenue_by_currency.length > 0 && (
              <DataTable
                columns={currencyColumns}
                rows={analytics.revenue_by_currency}
                rowKey={(r) => r.currency_code}
                caption="Per-currency revenue ledger summary"
              />
            )}
          </section>
        )}

        {/* Operational Health Report (ops.read) */}
        {canReadOps && (
          <section className="space-y-4">
            <div>
              <h2 className="text-base font-semibold text-foreground">
                Network & Reconciliation Summary
              </h2>
              <p className="text-xs text-muted-foreground">
                Live operational health snapshot from fleet monitoring and reconciliation engines.
              </p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <KpiCard
                title="Routers Online"
                value={
                  networkSummary
                    ? `${networkSummary.online_routers}/${networkSummary.total_routers}`
                    : "—"
                }
                subtitle={
                  networkSummary
                    ? `${networkSummary.degraded_routers} degraded · ${networkSummary.offline_routers} offline`
                    : undefined
                }
                loading={loading}
              />
              <KpiCard
                title="Active Network Sessions"
                value={networkSummary ? networkSummary.active_sessions : "—"}
                subtitle={
                  networkSummary
                    ? `${networkSummary.suspected_stale_sessions} suspected stale`
                    : undefined
                }
                loading={loading}
              />
              <KpiCard
                title="Open Recon Findings"
                value={reconSummary ? reconSummary.open_findings : "—"}
                subtitle={
                  reconSummary
                    ? `${reconSummary.open_by_severity.CRITICAL ?? 0} critical · ${reconSummary.open_by_severity.HIGH ?? 0} high`
                    : undefined
                }
                loading={loading}
              />
              <KpiCard
                title="Latest Recon Run"
                value={reconSummary?.latest_run?.status || "None"}
                subtitle={
                  reconSummary?.latest_run
                    ? `${reconSummary.latest_run.records_inspected} records inspected`
                    : "No runs recorded"
                }
                icon={<ShieldCheck className="h-4 w-4" aria-hidden="true" />}
                loading={loading}
              />
            </div>
          </section>
        )}

        {/* Deferred capabilities notice */}
        <div className="rounded-xl border border-border bg-muted/40 px-4 py-3 text-xs text-muted-foreground">
          Custom date-range SQL queries and automated scheduled email/PDF report delivery are
          deferred until dedicated backend reporting endpoints are introduced. CSV exports above
          reflect the exact loaded 30-day SQL aggregation rows.
        </div>

        {/* Authoritative Backend Aggregation Readiness Matrix */}
        <section className="space-y-3">
          <div>
            <h2 className="text-base font-semibold text-foreground">
              Backend Aggregation Readiness
            </h2>
            <p className="text-xs text-muted-foreground">
              Authoritative inventory of executive operational and business intelligence metrics.
            </p>
          </div>
          <DataTable
            columns={capabilityColumns}
            rows={CAPABILITY_ROWS}
            rowKey={(r) => r.id}
            caption="Executive analytics backend readiness matrix"
          />
        </section>
      </div>
    </PermissionGate>
  );
}
