import type {
  AccountingAnomaly,
  AllocatedRefundCreatePayload,
  AllocatedRefundResult,
  AnomalyResolvePayload,
  DisconnectAttempt,
  ProvisioningJob,
  Subscription,
} from "@wiflow/types";

import { apiRequest, buildQueryString, type ApiResult } from "@/lib/api-client";

export function listSubscriptions(): Promise<ApiResult<Subscription[]>> {
  return apiRequest<Subscription[]>("/api/v1/subscriptions");
}

export function suspendSubscription(
  subscriptionId: string,
  reason: string
): Promise<ApiResult<Subscription>> {
  return apiRequest<Subscription>(`/api/v1/subscriptions/${subscriptionId}/suspend`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function listProvisioningJobs(): Promise<ApiResult<ProvisioningJob[]>> {
  return apiRequest<ProvisioningJob[]>("/api/v1/subscriptions/provisioning-jobs");
}

export function retryProvisioningJob(jobId: string): Promise<ApiResult<ProvisioningJob>> {
  return apiRequest<ProvisioningJob>(`/api/v1/subscriptions/provisioning-jobs/${jobId}/retry`, {
    method: "POST",
  });
}

export function listDisconnectAttempts(): Promise<ApiResult<DisconnectAttempt[]>> {
  return apiRequest<DisconnectAttempt[]>("/api/v1/subscriptions/disconnect-attempts");
}

export function listAccountingAnomalies(
  resolutionStatus?: string
): Promise<ApiResult<AccountingAnomaly[]>> {
  const qs = buildQueryString({ resolution_status: resolutionStatus });
  return apiRequest<AccountingAnomaly[]>(`/api/v1/subscriptions/accounting/anomalies${qs}`);
}

export function resolveAccountingAnomaly(
  anomalyId: string,
  payload: AnomalyResolvePayload
): Promise<ApiResult<AccountingAnomaly>> {
  return apiRequest<AccountingAnomaly>(
    `/api/v1/subscriptions/accounting/anomalies/${anomalyId}/resolve`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function createAllocatedRefund(
  paymentId: string,
  payload: AllocatedRefundCreatePayload
): Promise<ApiResult<AllocatedRefundResult>> {
  return apiRequest<AllocatedRefundResult>(
    `/api/v1/subscriptions/payments/${paymentId}/allocated-refunds`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function processSubscriptionOutbox(): Promise<ApiResult<Record<string, number>>> {
  return apiRequest<Record<string, number>>("/api/v1/subscriptions/process-outbox", {
    method: "POST",
  });
}

export function sweepDueSubscriptions(): Promise<ApiResult<Record<string, number>>> {
  return apiRequest<Record<string, number>>("/api/v1/subscriptions/sweep-due", {
    method: "POST",
  });
}
