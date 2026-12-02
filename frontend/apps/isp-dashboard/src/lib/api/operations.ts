import type {
  ReconciliationFinding,
  ReconciliationFindingReviewPayload,
  ReconciliationRun,
  ReconciliationRunCreatePayload,
  ReconciliationSummary,
  RecoveryApprovalPayload,
  RecoveryEvent,
  RecoveryOperation,
  RecoverySummary,
  RecoverySweepResult,
  StuckJobsReport,
  TenantQueuesReport,
} from "@wiflow/types";

import { apiRequest, buildQueryString, type ApiResult } from "@/lib/api-client";

export function getReconciliationSummary(): Promise<ApiResult<ReconciliationSummary>> {
  return apiRequest<ReconciliationSummary>("/api/v1/ops/reconciliation/summary");
}

export function getTenantQueues(): Promise<ApiResult<TenantQueuesReport>> {
  return apiRequest<TenantQueuesReport>("/api/v1/ops/queues");
}

export function listReconciliationRuns(params?: {
  limit?: number;
  offset?: number;
}): Promise<ApiResult<ReconciliationRun[]>> {
  const qs = buildQueryString({
    limit: params?.limit ?? 50,
    offset: params?.offset ?? 0,
  });
  return apiRequest<ReconciliationRun[]>(`/api/v1/ops/reconciliation/runs${qs}`);
}

export function triggerReconciliationRun(
  payload: ReconciliationRunCreatePayload = {}
): Promise<ApiResult<ReconciliationRun>> {
  const batchSize = Math.max(1, Math.min(payload.batch_size ?? 200, 1000));
  return apiRequest<ReconciliationRun>("/api/v1/ops/reconciliation/run", {
    method: "POST",
    body: JSON.stringify({
      batch_size: batchSize,
      rule_groups: payload.rule_groups ?? null,
    }),
  });
}

export function listReconciliationFindings(params?: {
  classification?: string;
  severity?: string;
  resolution_status?: string;
  rule_code?: string;
  resource_type?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<ReconciliationFinding[]>> {
  const qs = buildQueryString({
    classification: params?.classification,
    severity: params?.severity,
    resolution_status: params?.resolution_status,
    rule_code: params?.rule_code,
    resource_type: params?.resource_type,
    limit: params?.limit ?? 50,
    offset: params?.offset ?? 0,
  });
  return apiRequest<ReconciliationFinding[]>(`/api/v1/ops/reconciliation/findings${qs}`);
}

export function reviewReconciliationFinding(
  findingId: string,
  payload: ReconciliationFindingReviewPayload
): Promise<ApiResult<ReconciliationFinding>> {
  return apiRequest<ReconciliationFinding>(`/api/v1/ops/reconciliation/findings/${findingId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function getRecoverySummary(): Promise<ApiResult<RecoverySummary>> {
  return apiRequest<RecoverySummary>("/api/v1/ops/recovery/summary");
}

export function listRecoveryOperations(params?: {
  status?: string;
  action_type?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<RecoveryOperation[]>> {
  const qs = buildQueryString({
    status: params?.status,
    action_type: params?.action_type,
    limit: params?.limit ?? 50,
    offset: params?.offset ?? 0,
  });
  return apiRequest<RecoveryOperation[]>(`/api/v1/ops/recovery/operations${qs}`);
}

export function listRecoveryEvents(params?: {
  operation_id?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<RecoveryEvent[]>> {
  const qs = buildQueryString({
    operation_id: params?.operation_id,
    limit: params?.limit ?? 100,
    offset: params?.offset ?? 0,
  });
  return apiRequest<RecoveryEvent[]>(`/api/v1/ops/recovery/events${qs}`);
}

export function triggerRecoverySweep(
  maxOperations = 25
): Promise<ApiResult<RecoverySweepResult>> {
  // Enforce backend hard cap of 25 operations per bounded sweep.
  const bounded = Math.max(1, Math.min(maxOperations, 25));
  return apiRequest<RecoverySweepResult>("/api/v1/ops/recovery/sweep", {
    method: "POST",
    body: JSON.stringify({ max_operations: bounded }),
  });
}

export function cancelRecoveryOperation(
  operationId: string,
  reason: string
): Promise<ApiResult<RecoveryOperation>> {
  return apiRequest<RecoveryOperation>(`/api/v1/ops/recovery/operations/${operationId}/cancel`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function approveDeadLetterJobReplay(
  jobId: string,
  payload: RecoveryApprovalPayload
): Promise<ApiResult<RecoveryOperation>> {
  return apiRequest<RecoveryOperation>(`/api/v1/ops/recovery/provisioning-jobs/${jobId}/replay`, {
    method: "POST",
    body: JSON.stringify({
      reason: payload.reason,
      execute_now: payload.execute_now ?? true,
    }),
  });
}

export function approveFailedOutboxReplay(
  eventId: string,
  payload: RecoveryApprovalPayload
): Promise<ApiResult<RecoveryOperation>> {
  return apiRequest<RecoveryOperation>(`/api/v1/ops/recovery/outbox-events/${eventId}/replay`, {
    method: "POST",
    body: JSON.stringify({
      reason: payload.reason,
      execute_now: payload.execute_now ?? true,
    }),
  });
}

export function listStuckJobs(): Promise<ApiResult<StuckJobsReport>> {
  return apiRequest<StuckJobsReport>("/api/v1/ops/jobs/stuck");
}
