"use client";

import type {
  MonitoredRouterItem,
  OperationalIncident,
  PaymentRecord,
  ReconciliationFinding,
  SiteHealthSummaryItem,
  Subscription,
} from "@wiflow/types";
import {
  Activity,
  AlertTriangle,
  Building2,
  CreditCard,
  Radio,
  RefreshCw,
  ShieldCheck,
  Wifi,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  CardSkeleton,
  DataTable,
  DistributionBar,
  EmptyState,
  ErrorBanner,
  KpiCard,
  PageHeader,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { fetchAnalyticsOverview } from "@/lib/api/analytics";
import {
  fetchExecutiveDashboardData,
  type ExecutiveDashboardSnapshot,
} from "@/lib/api/dashboard";
import { listPayments } from "@/lib/api/payments";
import { listSubscriptions } from "@/lib/api/subscriptions";
import type { AnalyticsOverviewResponse } from "@/types/analytics";

import { AnalyticsKpiCards } from "./AnalyticsKpiCards";
import { ExpiringSoonWidget, RecentPaymentsWidget } from "./ExecutiveWidgets";

/** Wraps the analytics client so a thrown error becomes an ApiResult failure. */
async function fetchAnalyticsSafely(): Promise<Awaited<ReturnType<typeof fetchAnalyticsOverview>>> {
  try {
    return await fetchAnalyticsOverview();
  } catch {
    return {
      ok: false,
      status: 0,
      data: null,
      error: "Unable to load analytics overview.",
      errorCode: null,
    };
  }
}

function formatAvailability(online: number, total: number): string {
  if (total <= 0) return "—";
  return `${Math.round((online / total) * 100)}%`;
}

export default function DashboardOverviewPage() {
  const { auth, workspace, hasPermission } = useAuth();
  const canReadOps = hasPermission("ops.read");
  const activeTenantId = auth?.active_tenant_id ?? null;

  const [snapshotState, setSnapshotState] = useState<{
    tenantId: string | null;
    data: ExecutiveDashboardSnapshot;
  } | null>(null);
  const [loading, setLoading] = useState(Boolean(canReadOps && activeTenantId));
  const [refreshing, setRefreshing] = useState(false);
  const snapshotRequestId = useRef(0);

  const loadSnapshot = useCallback(
    async (isManualRefresh = false) => {
      if (!canReadOps || !activeTenantId) return;
      const requestId = ++snapshotRequestId.current;
      if (isManualRefresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      const data = await fetchExecutiveDashboardData();
      // Ignore responses from superseded requests (tenant switch, newer refresh, or unmount).
      if (requestId !== snapshotRequestId.current) return;
      setSnapshotState({ tenantId: activeTenantId, data });
      setLoading(false);
      setRefreshing(false);
    },
    [canReadOps, activeTenantId],
  );

  useEffect(() => {
    if (!canReadOps || !activeTenantId) return;
    const requestId = ++snapshotRequestId.current;
    async function fetchInitial() {
      const data = await fetchExecutiveDashboardData();
      if (requestId !== snapshotRequestId.current) return;
      setSnapshotState({ tenantId: activeTenantId, data });
      setLoading(false);
      setRefreshing(false);
    }
    void fetchInitial();
    return () => {
      // Invalidate any in-flight initial or manual refresh on tenant change, permission change, or unmount.
      snapshotRequestId.current += 1;
    };
  }, [canReadOps, activeTenantId]);

  // Business intelligence analytics (GET /api/v1/analytics/overview, requires payments.read).
  // Results and errors are tagged with the tenant that requested them and only shown for the
  // currently active tenant, so a previous tenant's data can never be displayed.
  const canReadAnalytics = hasPermission("payments.read");
  const [analyticsState, setAnalyticsState] = useState<{
    tenantId: string;
    data: AnalyticsOverviewResponse;
  } | null>(null);
  const [analyticsErrorState, setAnalyticsErrorState] = useState<{
    tenantId: string;
    message: string;
  } | null>(null);
  const [analyticsRefreshingTenantId, setAnalyticsRefreshingTenantId] = useState<string | null>(
    null,
  );
  const analyticsRequestId = useRef(0);

  // Applies a response only if no newer request, tenant change, or unmount has superseded it.
  const applyAnalyticsResult = useCallback(
    (
      requestId: number,
      tenantId: string,
      result: Awaited<ReturnType<typeof fetchAnalyticsOverview>>,
    ) => {
      if (requestId !== analyticsRequestId.current) return;
      if (result.ok && result.data) {
        setAnalyticsState({ tenantId, data: result.data });
        setAnalyticsErrorState(null);
      } else {
        // Preserve any last-known-good analyticsState for this tenant so a failed refresh
        // shows a non-destructive error banner rather than wiping valid displayed data.
        setAnalyticsErrorState({
          tenantId,
          message: result.error || "Unable to load analytics overview.",
        });
      }
      setAnalyticsRefreshingTenantId(null);
    },
    [],
  );

  // Manual refresh / retry (event handler): clear the error so the loading state is shown.
  const refreshAnalytics = useCallback(() => {
    if (!canReadAnalytics || !activeTenantId) return;
    const requestId = ++analyticsRequestId.current;
    setAnalyticsErrorState(null);
    setAnalyticsRefreshingTenantId(activeTenantId);
    void fetchAnalyticsSafely().then((result) =>
      applyAnalyticsResult(requestId, activeTenantId, result),
    );
  }, [canReadAnalytics, activeTenantId, applyAnalyticsResult]);

  useEffect(() => {
    if (!canReadAnalytics || !activeTenantId) return;
    const requestId = ++analyticsRequestId.current;
    async function fetchInitialAnalytics() {
      const result = await fetchAnalyticsSafely();
      applyAnalyticsResult(requestId, activeTenantId as string, result);
    }
    void fetchInitialAnalytics();
    return () => {
      // Invalidate any in-flight request on tenant change, permission change or unmount.
      analyticsRequestId.current += 1;
    };
  }, [canReadAnalytics, activeTenantId, applyAnalyticsResult]);

  // Expiring Soon subscriptions (GET /api/v1/subscriptions, requires subscriptions.read)
  const canReadSubscriptions = hasPermission("subscriptions.read");
  const [subsState, setSubsState] = useState<{
    tenantId: string;
    items: Subscription[];
    error: string | null;
  } | null>(null);
  const subsRequestId = useRef(0);

  const loadSubscriptionsWidget = useCallback(async () => {
    if (!canReadSubscriptions || !activeTenantId) return;
    const reqId = ++subsRequestId.current;
    try {
      const res = await listSubscriptions();
      if (reqId !== subsRequestId.current) return;
      if (res?.ok && res.data) {
        setSubsState({ tenantId: activeTenantId, items: res.data, error: null });
      } else if (res) {
        setSubsState({
          tenantId: activeTenantId,
          items: [],
          error: res.error || "Unable to load subscriptions.",
        });
      }
    } catch {
      if (reqId !== subsRequestId.current) return;
      setSubsState({
        tenantId: activeTenantId,
        items: [],
        error: "Unable to load subscriptions.",
      });
    }
  }, [canReadSubscriptions, activeTenantId]);

  useEffect(() => {
    if (!canReadSubscriptions || !activeTenantId) return;
    const reqId = ++subsRequestId.current;
    async function fetchSubs() {
      try {
        const res = await listSubscriptions();
        if (reqId !== subsRequestId.current) return;
        if (res?.ok && res.data) {
          setSubsState({ tenantId: activeTenantId as string, items: res.data, error: null });
        } else if (res) {
          setSubsState({
            tenantId: activeTenantId as string,
            items: [],
            error: res.error || "Unable to load subscriptions.",
          });
        }
      } catch {
        if (reqId !== subsRequestId.current) return;
        setSubsState({ tenantId: activeTenantId as string, items: [], error: null });
      }
    }
    void fetchSubs();
    return () => {
      subsRequestId.current += 1;
    };
  }, [canReadSubscriptions, activeTenantId]);

  // Recent Payments feed (GET /api/v1/payments, requires payments.read)
  const [recentPaymentsState, setRecentPaymentsState] = useState<{
    tenantId: string;
    items: PaymentRecord[];
    error: string | null;
  } | null>(null);
  const paymentsRequestId = useRef(0);

  const loadRecentPaymentsWidget = useCallback(async () => {
    if (!canReadAnalytics || !activeTenantId) return;
    const reqId = ++paymentsRequestId.current;
    try {
      const res = await listPayments();
      if (reqId !== paymentsRequestId.current) return;
      if (res?.ok && res.data) {
        setRecentPaymentsState({ tenantId: activeTenantId, items: res.data, error: null });
      } else if (res) {
        setRecentPaymentsState({
          tenantId: activeTenantId,
          items: [],
          error: res.error || "Unable to load recent payments.",
        });
      }
    } catch {
      if (reqId !== paymentsRequestId.current) return;
      setRecentPaymentsState({
        tenantId: activeTenantId,
        items: [],
        error: "Unable to load recent payments.",
      });
    }
  }, [canReadAnalytics, activeTenantId]);

  useEffect(() => {
    if (!canReadAnalytics || !activeTenantId) return;
    const reqId = ++paymentsRequestId.current;
    async function fetchRecentPayments() {
      try {
        const res = await listPayments();
        if (reqId !== paymentsRequestId.current) return;
        if (res?.ok && res.data) {
          setRecentPaymentsState({
            tenantId: activeTenantId as string,
            items: res.data,
            error: null,
          });
        } else if (res) {
          setRecentPaymentsState({
            tenantId: activeTenantId as string,
            items: [],
            error: res.error || "Unable to load recent payments.",
          });
        }
      } catch {
        if (reqId !== paymentsRequestId.current) return;
        setRecentPaymentsState({
          tenantId: activeTenantId as string,
          items: [],
          error: null,
        });
      }
    }
    void fetchRecentPayments();
    return () => {
      paymentsRequestId.current += 1;
    };
  }, [canReadAnalytics, activeTenantId]);

  if (!auth) return null;

  const snapshot =
    snapshotState && snapshotState.tenantId === activeTenantId ? snapshotState.data : null;

  const analytics =
    analyticsState && analyticsState.tenantId === activeTenantId ? analyticsState.data : null;
  const analyticsError =
    analyticsErrorState && analyticsErrorState.tenantId === activeTenantId
      ? analyticsErrorState.message
      : null;
  const analyticsLoading =
    (!analytics && !analyticsError) || analyticsRefreshingTenantId === activeTenantId;

  const network = snapshot?.network.ok ? snapshot.network.data : null;
  const reconciliation = snapshot?.reconciliation.ok ? snapshot.reconciliation.data : null;
  const jobs = snapshot?.jobs.ok ? snapshot.jobs.data : null;
  const recovery = snapshot?.recovery.ok ? snapshot.recovery.data : null;
  const unhealthyRouters = snapshot?.unhealthyRouters.ok
    ? snapshot.unhealthyRouters.data?.items || []
    : [];
  const openFindings = snapshot?.openFindings.ok ? snapshot.openFindings.data || [] : [];
  const activeIncidents = snapshot?.activeIncidents?.ok ? snapshot.activeIncidents.data || [] : [];

  const failedEndpoints = snapshot
    ? [
        !snapshot.network.ok ? `Network (${snapshot.network.error})` : null,
        !snapshot.reconciliation.ok ? `Reconciliation (${snapshot.reconciliation.error})` : null,
        !snapshot.jobs.ok ? `Jobs (${snapshot.jobs.error})` : null,
        !snapshot.recovery.ok ? `Recovery (${snapshot.recovery.error})` : null,
        snapshot.activeIncidents && !snapshot.activeIncidents.ok
          ? `Incidents (${snapshot.activeIncidents.error})`
          : null,
      ].filter((msg): msg is string => Boolean(msg))
    : [];

  const siteColumns: DataTableColumn<SiteHealthSummaryItem>[] = [
    {
      key: "site",
      header: "Network Site",
      render: (s) => (
        <div>
          <p className="font-medium text-slate-900">{s.site_name}</p>
          {s.site_code && <p className="font-mono text-xs text-slate-500">{s.site_code}</p>}
        </div>
      ),
    },
    {
      key: "online",
      header: "Online",
      align: "right",
      render: (s) => <span className="font-semibold text-emerald-700">{s.online}</span>,
    },
    {
      key: "degraded",
      header: "Degraded",
      align: "right",
      render: (s) => <span className="font-medium text-amber-700">{s.degraded}</span>,
    },
    {
      key: "offline",
      header: "Offline",
      align: "right",
      render: (s) => <span className="font-medium text-rose-700">{s.offline}</span>,
    },
    {
      key: "total",
      header: "Total",
      align: "right",
      render: (s) => <span className="font-medium text-slate-800">{s.total_routers}</span>,
    },
  ];

  const unhealthyRouterColumns: DataTableColumn<MonitoredRouterItem>[] = [
    {
      key: "name",
      header: "Router",
      render: (r) => (
        <div>
          <p className="font-medium text-slate-900">{r.name}</p>
          <p className="text-xs text-slate-500">{r.site_name || r.nas_identifier}</p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => <StatusBadge label={r.status} tone={toneForStatus(r.status)} dot />,
    },
    {
      key: "sessions",
      header: "Sessions",
      align: "right",
      render: (r) => <span className="font-medium text-slate-800">{r.active_sessions}</span>,
    },
    {
      key: "resources",
      header: "CPU / Mem",
      align: "right",
      render: (r) => (
        <span className="font-mono text-xs text-slate-600">
          {r.latest_cpu_load_pct !== null ? `${r.latest_cpu_load_pct}%` : "—"} /{" "}
          {r.latest_memory_used_pct !== null ? `${r.latest_memory_used_pct}%` : "—"}
        </span>
      ),
    },
  ];

  const findingColumns: DataTableColumn<ReconciliationFinding>[] = [
    {
      key: "rule",
      header: "Finding",
      render: (f) => (
        <div className="max-w-xs">
          <p className="truncate font-medium text-slate-900">{f.summary}</p>
          <p className="font-mono text-xs text-slate-500">{f.rule_code}</p>
        </div>
      ),
    },
    {
      key: "severity",
      header: "Severity",
      render: (f) => <StatusBadge label={f.severity} tone={toneForStatus(f.severity)} />,
    },
    {
      key: "classification",
      header: "Classification",
      render: (f) => <span className="text-xs text-slate-600">{f.classification}</span>,
    },
  ];

  const incidentColumns: DataTableColumn<OperationalIncident>[] = [
    {
      key: "incident",
      header: "Incident",
      render: (inc) => (
        <div className="max-w-xs">
          <p className="truncate font-medium text-slate-900">{inc.title}</p>
          <p className="font-mono text-xs text-slate-500">{inc.source_subsystem}</p>
        </div>
      ),
    },
    {
      key: "severity",
      header: "Severity",
      render: (inc) => <StatusBadge label={inc.severity} tone={toneForStatus(inc.severity)} />,
    },
    {
      key: "status",
      header: "Status",
      render: (inc) => <StatusBadge label={inc.status} tone={toneForStatus(inc.status)} dot />,
    },
  ];

  const criticalAndHighFindings =
    (reconciliation?.open_by_severity.CRITICAL ?? 0) +
    (reconciliation?.open_by_severity.HIGH ?? 0);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Executive Overview"
        title={workspace?.settings.brand_name || workspace?.tenant.name || "ISP Operations Overview"}
        description="Live tenant-scoped network availability, active RADIUS sessions, and financial reconciliation posture."
        actions={
          <div className="flex items-center gap-2.5">
            {workspace && (
              <StatusBadge
                label={`${workspace.tenant.status} · ${workspace.tenant.currency_code}`}
                tone={toneForStatus(workspace.tenant.status)}
                dot
              />
            )}
            {canReadOps && activeTenantId && (
              <button
                type="button"
                disabled={loading || refreshing}
                onClick={() => void loadSnapshot(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
                  aria-hidden="true"
                />
                Refresh
              </button>
            )}
          </div>
        }
      />

      {!activeTenantId ? (
        <EmptyState
          icon={<Building2 className="h-5 w-5" aria-hidden="true" />}
          title="No active ISP tenant selected"
          description="Select an authorized ISP workspace from the tenant switcher in the top bar to load live operational metrics."
        />
      ) : !canReadOps ? (
        <div className="space-y-4">
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <KpiCard
              title="Tenant Workspace"
              value={workspace?.tenant.name || "Active"}
              subtitle={workspace ? `Slug: ${workspace.tenant.slug}` : undefined}
              icon={<Building2 className="h-4 w-4" aria-hidden="true" />}
            />
            <KpiCard
              title="SaaS Plan"
              value={workspace?.subscription?.plan_name || "Unassigned"}
              subtitle={workspace?.subscription?.status || "No active plan"}
              icon={<CreditCard className="h-4 w-4" aria-hidden="true" />}
            />
            <KpiCard
              title="Assigned Permissions"
              value={auth.permissions.length}
              subtitle="Operational telemetry requires ops.read"
              icon={<ShieldCheck className="h-4 w-4" aria-hidden="true" />}
            />
          </section>
          <EmptyState
            icon={<ShieldCheck className="h-5 w-5" aria-hidden="true" />}
            title="Operational telemetry restricted"
            description="Your role does not include the ops.read permission required to view live network fleet, session, and reconciliation summaries."
          />
        </div>
      ) : (
        <>
          {failedEndpoints.length > 0 && (
            <ErrorBanner
              title="Some operational metrics could not be loaded"
              message={failedEndpoints.join(" · ")}
              onRetry={() => void loadSnapshot(true)}
            />
          )}

          {/* Executive KPI Cards */}
          <section aria-label="Executive KPIs" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {loading ? (
              Array.from({ length: 4 }).map((_, idx) => <CardSkeleton key={idx} />)
            ) : (
              <>
                <KpiCard
                  title="Active Network Sessions"
                  value={network ? network.active_sessions : "—"}
                  subtitle={
                    network
                      ? `${network.suspected_stale_sessions} suspected stale · ${network.open_accounting_anomalies} anomalies`
                      : "Network summary unavailable"
                  }
                  icon={<Wifi className="h-4 w-4" aria-hidden="true" />}
                />

                <KpiCard
                  title="Router Availability"
                  value={
                    network
                      ? formatAvailability(network.online_routers, network.total_routers)
                      : "—"
                  }
                  subtitle={
                    network
                      ? `${network.online_routers} of ${network.total_routers} online (${network.offline_routers} offline)`
                      : "Network summary unavailable"
                  }
                  badge={
                    network
                      ? {
                          label: network.overall_status,
                          tone: toneForStatus(network.overall_status),
                        }
                      : undefined
                  }
                  icon={<Radio className="h-4 w-4" aria-hidden="true" />}
                />

                <KpiCard
                  title="Open Reconciliation Findings"
                  value={reconciliation ? reconciliation.open_findings : "—"}
                  subtitle={
                    reconciliation
                      ? `${criticalAndHighFindings} high/critical · ${reconciliation.total_findings} total`
                      : "Reconciliation summary unavailable"
                  }
                  badge={
                    reconciliation
                      ? {
                          label: criticalAndHighFindings > 0 ? "Action Needed" : "Balanced",
                          tone: criticalAndHighFindings > 0 ? "danger" : "success",
                        }
                      : undefined
                  }
                  icon={<AlertTriangle className="h-4 w-4" aria-hidden="true" />}
                />

                <KpiCard
                  title="Provisioning & Recovery"
                  value={jobs ? jobs.failed + jobs.dead_letter : "—"}
                  subtitle={
                    jobs && recovery
                      ? `${jobs.pending + jobs.running} active jobs · ${recovery.total_operations} recovery ops`
                      : "Jobs or recovery summary unavailable"
                  }
                  badge={
                    recovery
                      ? {
                          label: recovery.circuit_breaker_open ? "Circuit Open" : "Nominal",
                          tone: recovery.circuit_breaker_open ? "danger" : "success",
                        }
                      : undefined
                  }
                  icon={<Activity className="h-4 w-4" aria-hidden="true" />}
                />
              </>
            )}
          </section>

          {/* Visual Status Distributions (strictly backed by server SQL aggregations) */}
          {!loading && (network || reconciliation || jobs) && (
            <section
              aria-label="Operational status distributions"
              className="grid gap-4 lg:grid-cols-3"
            >
              {network && (
                <DistributionBar
                  title="Router Fleet Distribution"
                  subtitle={`CoA ACK rate: ${
                    network.coa_summary.ack_rate_pct !== null
                      ? `${network.coa_summary.ack_rate_pct}%`
                      : "No CoA attempts"
                  }`}
                  emptyMessage="No MikroTik routers registered for this tenant yet."
                  segments={[
                    {
                      key: "online",
                      label: "Online",
                      count: network.online_routers,
                      colorClass: "bg-emerald-500",
                      dotClass: "bg-emerald-500",
                    },
                    {
                      key: "degraded",
                      label: "Degraded",
                      count: network.degraded_routers,
                      colorClass: "bg-amber-500",
                      dotClass: "bg-amber-500",
                    },
                    {
                      key: "offline",
                      label: "Offline",
                      count: network.offline_routers,
                      colorClass: "bg-rose-500",
                      dotClass: "bg-rose-500",
                    },
                    {
                      key: "maintenance",
                      label: "Maintenance",
                      count: network.maintenance_routers,
                      colorClass: "bg-sky-400",
                      dotClass: "bg-sky-400",
                    },
                    {
                      key: "registered",
                      label: "Registered",
                      count: network.registered_routers,
                      colorClass: "bg-slate-400",
                      dotClass: "bg-slate-400",
                    },
                  ]}
                />
              )}

              {reconciliation && (
                <DistributionBar
                  title="Open Findings by Severity"
                  subtitle={
                    reconciliation.latest_run
                      ? `Last run: ${reconciliation.latest_run.status}`
                      : "No reconciliation runs recorded"
                  }
                  emptyMessage="Zero open financial or subscription reconciliation findings."
                  segments={[
                    {
                      key: "critical",
                      label: "Critical",
                      count: reconciliation.open_by_severity.CRITICAL ?? 0,
                      colorClass: "bg-rose-600",
                      dotClass: "bg-rose-600",
                    },
                    {
                      key: "high",
                      label: "High",
                      count: reconciliation.open_by_severity.HIGH ?? 0,
                      colorClass: "bg-orange-500",
                      dotClass: "bg-orange-500",
                    },
                    {
                      key: "medium",
                      label: "Medium",
                      count: reconciliation.open_by_severity.MEDIUM ?? 0,
                      colorClass: "bg-amber-400",
                      dotClass: "bg-amber-400",
                    },
                    {
                      key: "low",
                      label: "Low",
                      count: reconciliation.open_by_severity.LOW ?? 0,
                      colorClass: "bg-sky-500",
                      dotClass: "bg-sky-500",
                    },
                  ]}
                />
              )}

              {jobs && (
                <DistributionBar
                  title="Provisioning Jobs"
                  subtitle={`${jobs.stuck_running} stuck running · ${jobs.total_attempts} total attempts`}
                  emptyMessage="No subscriber provisioning jobs recorded yet."
                  segments={[
                    {
                      key: "succeeded",
                      label: "Succeeded",
                      count: jobs.succeeded,
                      colorClass: "bg-emerald-500",
                      dotClass: "bg-emerald-500",
                    },
                    {
                      key: "running",
                      label: "Running",
                      count: jobs.running + jobs.pending,
                      colorClass: "bg-sky-500",
                      dotClass: "bg-sky-500",
                    },
                    {
                      key: "retry",
                      label: "Partial Retry",
                      count: jobs.partial_retry,
                      colorClass: "bg-amber-500",
                      dotClass: "bg-amber-500",
                    },
                    {
                      key: "failed",
                      label: "Failed / DLQ",
                      count: jobs.failed + jobs.dead_letter,
                      colorClass: "bg-rose-500",
                      dotClass: "bg-rose-500",
                    },
                  ]}
                />
              )}
            </section>
          )}

          {/* Actionable Live Tables */}
          <section className="grid gap-6 xl:grid-cols-2">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Unhealthy Routers Requiring Attention
                  </h2>
                  <p className="text-xs text-slate-500">
                    Live monitored devices with offline, degraded, stale, or resource-pressure flags.
                  </p>
                </div>
                <Link
                  href="/dashboard/network"
                  className="text-xs font-medium text-sky-600 hover:underline"
                >
                  View network
                </Link>
              </div>
              <DataTable
                columns={unhealthyRouterColumns}
                rows={unhealthyRouters}
                rowKey={(r) => r.router_id}
                loading={loading}
                error={
                  snapshot && !snapshot.unhealthyRouters.ok
                    ? snapshot.unhealthyRouters.error
                    : null
                }
                onRetry={() => void loadSnapshot(true)}
                emptyTitle="All routers healthy"
                emptyDescription="No routers are currently offline, degraded, or experiencing resource pressure."
                caption="Unhealthy monitored routers"
              />
            </div>

            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Open Reconciliation Findings
                  </h2>
                  <p className="text-xs text-slate-500">
                    Most recent open payment, refund, or subscription discrepancies.
                  </p>
                </div>
                <Link
                  href="/dashboard/operations"
                  className="text-xs font-medium text-sky-600 hover:underline"
                >
                  View operations
                </Link>
              </div>
              <DataTable
                columns={findingColumns}
                rows={openFindings}
                rowKey={(f) => f.id}
                loading={loading}
                error={
                  snapshot && !snapshot.openFindings.ok ? snapshot.openFindings.error : null
                }
                onRetry={() => void loadSnapshot(true)}
                emptyTitle="No open discrepancies"
                emptyDescription="Financial and subscription reconciliation checks report zero open findings."
                caption="Open reconciliation findings"
              />
            </div>
          </section>

          {/* Open Operational Incidents */}
          <section className="space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-base font-semibold text-slate-900">
                  Open Operational Incidents
                </h2>
                <p className="text-xs text-slate-500">
                  Live tenant-scoped NOC incidents currently in OPEN state.
                </p>
              </div>
              <Link
                href="/dashboard/incidents"
                className="text-xs font-medium text-sky-600 hover:underline"
              >
                View incidents
              </Link>
            </div>
            <DataTable
              columns={incidentColumns}
              rows={activeIncidents}
              rowKey={(inc) => inc.id}
              loading={loading}
              error={
                snapshot?.activeIncidents && !snapshot.activeIncidents.ok
                  ? snapshot.activeIncidents.error
                  : null
              }
              onRetry={() => void loadSnapshot(true)}
              emptyTitle="No open incidents"
              emptyDescription="There are zero active OPEN NOC incidents for this tenant."
              caption="Open operational incidents"
            />
          </section>

          {/* Per-Site Fleet Breakdown */}
          {network && network.sites.length > 0 && (
            <section className="space-y-3">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Site Health Breakdown</h2>
                <p className="text-xs text-slate-500">
                  Router availability aggregated per network site.
                </p>
              </div>
              <DataTable
                columns={siteColumns}
                rows={network.sites}
                rowKey={(s) => s.site_id || s.site_name}
                caption="Per-site router health"
              />
            </section>
          )}

          {/* Commercial & Trend Analytics Readiness Link */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-slate-900">
                  Commercial & Trend Analytics Scope
                </h2>
                <p className="mt-0.5 text-xs text-slate-600">
                  Authoritative subscriber totals, per-currency M-Pesa revenue summaries, and
                  30-day revenue and activity trends are served live via{" "}
                  <span className="font-mono">GET /api/v1/analytics/overview</span> for roles with{" "}
                  <span className="font-mono">payments.read</span>.
                </p>
              </div>
              <Link
                href="/dashboard/reports"
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                View Analytics Readiness
              </Link>
            </div>
          </section>
        </>
      )}

      {canReadAnalytics && activeTenantId && (
        <section aria-label="Business intelligence overview" className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-ink-primary">
                Business Intelligence Overview
              </h2>
              <p className="text-xs text-ink-muted">
                Live tenant-scoped customer, subscription, payment, and revenue analytics.
              </p>
            </div>
            <button
              type="button"
              disabled={analyticsLoading}
              onClick={refreshAnalytics}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-3 py-1.5 text-xs font-medium text-ink-primary hover:bg-surface-hover disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${analyticsLoading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              Refresh analytics
            </button>
          </div>
          {analyticsError && (
            <ErrorBanner
              title={
                analytics
                  ? "Analytics refresh failed — showing last loaded data"
                  : "Analytics could not be loaded"
              }
              message={analyticsError}
              onRetry={refreshAnalytics}
            />
          )}
          {analytics ? (
            <AnalyticsKpiCards data={analytics} />
          ) : !analyticsError ? (
            <div
              className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3"
              aria-busy="true"
              aria-label="Loading analytics"
            >
              {Array.from({ length: 3 }).map((_, idx) => (
                <CardSkeleton key={idx} />
              ))}
            </div>
          ) : null}
        </section>
      )}

      {(canReadSubscriptions || canReadAnalytics) && activeTenantId && (
        <div className="grid gap-4 lg:grid-cols-2">
          {canReadSubscriptions && (
            <ExpiringSoonWidget
              subscriptions={
                subsState && subsState.tenantId === activeTenantId ? subsState.items : []
              }
              loading={!subsState || subsState.tenantId !== activeTenantId}
              error={
                subsState && subsState.tenantId === activeTenantId ? subsState.error : null
              }
              onRetry={() => void loadSubscriptionsWidget()}
            />
          )}
          {canReadAnalytics && (
            <RecentPaymentsWidget
              payments={
                recentPaymentsState && recentPaymentsState.tenantId === activeTenantId
                  ? recentPaymentsState.items
                  : []
              }
              loading={
                !recentPaymentsState || recentPaymentsState.tenantId !== activeTenantId
              }
              error={
                recentPaymentsState && recentPaymentsState.tenantId === activeTenantId
                  ? recentPaymentsState.error
                  : null
              }
              onRetry={() => void loadRecentPaymentsWidget()}
            />
          )}
        </div>
      )}
    </div>
  );
}
