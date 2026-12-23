import type {
  MonitoredRoutersPage,
  NetworkFleetSummary,
  NetworkSession,
  NetworkSite,
  NetworkSiteCreatePayload,
  RadiusNasSyncResult,
  RadiusOperationalSummary,
  RotateCredentialPayload,
  RouterCredentialMetadata,
  RouterDiagnostics,
  RouterHealthMetric,
  RouterPollRequestPayload,
  RouterPollSweepResult,
  RouterRecord,
  RouterRegisterPayload,
  UsageAggregate,
} from "@wiflow/types";

import { apiRequest, buildQueryString, type ApiResult } from "@/lib/api-client";

export function listNetworkSites(): Promise<ApiResult<NetworkSite[]>> {
  return apiRequest<NetworkSite[]>("/api/v1/network-sites");
}

export function createNetworkSite(
  payload: NetworkSiteCreatePayload
): Promise<ApiResult<NetworkSite>> {
  return apiRequest<NetworkSite>("/api/v1/network-sites", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listRouters(): Promise<ApiResult<RouterRecord[]>> {
  return apiRequest<RouterRecord[]>("/api/v1/routers");
}

export function registerRouter(payload: RouterRegisterPayload): Promise<ApiResult<RouterRecord>> {
  return apiRequest<RouterRecord>("/api/v1/routers", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function rotateRouterCredential(
  routerId: string,
  payload: RotateCredentialPayload
): Promise<ApiResult<RouterCredentialMetadata>> {
  return apiRequest<RouterCredentialMetadata>(`/api/v1/routers/${routerId}/credentials/rotate`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function runRouterHealthCheck(routerId: string): Promise<ApiResult<RouterHealthMetric>> {
  return apiRequest<RouterHealthMetric>(`/api/v1/routers/${routerId}/health-check`, {
    method: "POST",
  });
}

export function listRouterHealthMetrics(
  routerId: string
): Promise<ApiResult<RouterHealthMetric[]>> {
  return apiRequest<RouterHealthMetric[]>(`/api/v1/routers/${routerId}/health-metrics`);
}

export function getNetworkFleetSummary(): Promise<ApiResult<NetworkFleetSummary>> {
  return apiRequest<NetworkFleetSummary>("/api/v1/ops/network/summary");
}

export function listMonitoredRouters(params: {
  status?: string;
  site_id?: string;
  only_unhealthy?: boolean;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<MonitoredRoutersPage>> {
  const qs = buildQueryString(params);
  return apiRequest<MonitoredRoutersPage>(`/api/v1/ops/network/routers${qs}`);
}

export function getRouterDiagnostics(routerId: string): Promise<ApiResult<RouterDiagnostics>> {
  return apiRequest<RouterDiagnostics>(`/api/v1/ops/network/routers/${routerId}`);
}

export function getRadiusOperationalSummary(): Promise<ApiResult<RadiusOperationalSummary>> {
  return apiRequest<RadiusOperationalSummary>("/api/v1/ops/network/radius");
}

export function pollTenantRouters(
  payload: RouterPollRequestPayload
): Promise<ApiResult<RouterPollSweepResult>> {
  // Enforce backend bounds defensively: batch_size <= 20, max_routers <= 100, max_concurrency <= 4.
  const bounded: RouterPollRequestPayload = {
    batch_size: Math.max(1, Math.min(payload.batch_size, 20)),
    max_routers: Math.max(1, Math.min(payload.max_routers, 100)),
    max_concurrency: Math.max(1, Math.min(payload.max_concurrency, 4)),
  };
  return apiRequest<RouterPollSweepResult>("/api/v1/ops/network/routers/poll", {
    method: "POST",
    body: JSON.stringify(bounded),
  });
}

export function syncRouterNas(routerId: string): Promise<ApiResult<RadiusNasSyncResult>> {
  return apiRequest<RadiusNasSyncResult>(`/api/v1/radius/routers/${routerId}/sync-nas`, {
    method: "POST",
  });
}

export function listNetworkSessions(limit = 50): Promise<ApiResult<NetworkSession[]>> {
  const qs = buildQueryString({ limit: Math.max(1, Math.min(limit, 200)) });
  return apiRequest<NetworkSession[]>(`/api/v1/network/sessions${qs}`);
}

export function listUsageAggregates(limit = 50): Promise<ApiResult<UsageAggregate[]>> {
  const qs = buildQueryString({ limit: Math.max(1, Math.min(limit, 200)) });
  return apiRequest<UsageAggregate[]>(`/api/v1/network/usage${qs}`);
}
