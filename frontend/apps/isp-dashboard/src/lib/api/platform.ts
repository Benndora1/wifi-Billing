import type {
  SaasPlan,
  SaasPlanCreatePayload,
  TenantOnboardPayload,
  TenantStatusUpdatePayload,
  TenantSubscriptionUpdatePayload,
  TenantSummary,
  TenantWorkspace,
  WorkerHeartbeat,
} from "@wiflow/types";

import { apiRequest, type ApiResult } from "@/lib/api-client";

export function listPlatformTenants(): Promise<ApiResult<TenantSummary[]>> {
  return apiRequest<TenantSummary[]>("/api/v1/platform/tenants");
}

export function onboardPlatformTenant(
  payload: TenantOnboardPayload
): Promise<ApiResult<TenantWorkspace>> {
  return apiRequest<TenantWorkspace>("/api/v1/platform/tenants", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updatePlatformTenantStatus(
  tenantId: string,
  payload: TenantStatusUpdatePayload
): Promise<ApiResult<TenantSummary>> {
  return apiRequest<TenantSummary>(`/api/v1/platform/tenants/${tenantId}/status`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function updatePlatformTenantSubscription(
  tenantId: string,
  payload: TenantSubscriptionUpdatePayload
): Promise<ApiResult<TenantSummary>> {
  return apiRequest<TenantSummary>(
    `/api/v1/platform/tenants/${tenantId}/subscription`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
    }
  );
}

export function listSaasPlans(): Promise<ApiResult<SaasPlan[]>> {
  return apiRequest<SaasPlan[]>("/api/v1/platform/saas-plans");
}

export function createSaasPlan(
  payload: SaasPlanCreatePayload
): Promise<ApiResult<SaasPlan>> {
  return apiRequest<SaasPlan>("/api/v1/platform/saas-plans", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listPlatformWorkers(): Promise<ApiResult<WorkerHeartbeat[]>> {
  return apiRequest<WorkerHeartbeat[]>("/api/v1/ops/workers");
}
