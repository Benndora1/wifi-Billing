import type {
  JobsSummary,
  MonitoredRoutersPage,
  NetworkFleetSummary,
  OperationalIncident,
  ReconciliationFinding,
  ReconciliationSummary,
  RecoverySummary,
} from "@wiflow/types";

import { apiRequest, buildQueryString, type ApiResult } from "@/lib/api-client";

export interface ExecutiveDashboardSnapshot {
  network: ApiResult<NetworkFleetSummary>;
  reconciliation: ApiResult<ReconciliationSummary>;
  jobs: ApiResult<JobsSummary>;
  recovery: ApiResult<RecoverySummary>;
  unhealthyRouters: ApiResult<MonitoredRoutersPage>;
  openFindings: ApiResult<ReconciliationFinding[]>;
  activeIncidents: ApiResult<OperationalIncident[]>;
}

/**
 * Fetch authoritative tenant-scoped operational summaries for the Executive Dashboard.
 *
 * Only calls existing SQL-aggregated or bounded/paginated backend endpoints — never
 * computes financial or subscriber totals from truncated/unpaginated lists.
 */
export async function fetchExecutiveDashboardData(): Promise<ExecutiveDashboardSnapshot> {
  const routersQuery = buildQueryString({ only_unhealthy: true, limit: 5, offset: 0 });
  const findingsQuery = buildQueryString({ resolution_status: "OPEN", limit: 5, offset: 0 });
  const incidentsQuery = buildQueryString({ status: "OPEN", limit: 5, offset: 0 });

  const [
    network,
    reconciliation,
    jobs,
    recovery,
    unhealthyRouters,
    openFindings,
    activeIncidents,
  ] = await Promise.all([
    apiRequest<NetworkFleetSummary>("/api/v1/ops/network/summary"),
    apiRequest<ReconciliationSummary>("/api/v1/ops/reconciliation/summary"),
    apiRequest<JobsSummary>("/api/v1/ops/jobs/summary"),
    apiRequest<RecoverySummary>("/api/v1/ops/recovery/summary"),
    apiRequest<MonitoredRoutersPage>(`/api/v1/ops/network/routers${routersQuery}`),
    apiRequest<ReconciliationFinding[]>(`/api/v1/ops/reconciliation/findings${findingsQuery}`),
    apiRequest<OperationalIncident[]>(`/api/v1/ops/incidents${incidentsQuery}`),
  ]);

  return {
    network,
    reconciliation,
    jobs,
    recovery,
    unhealthyRouters,
    openFindings,
    activeIncidents,
  };
}
