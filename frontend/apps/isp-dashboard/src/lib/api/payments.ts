import type {
  GatewayAccount,
  GatewayAccountCreated,
  GatewayAccountCreatePayload,
  ManualReconciliationPayload,
  PaymentAllocation,
  PaymentIntent,
  PaymentOutboxEvent,
  PaymentReconciliation,
  PaymentRecord,
  PaymentRefund,
  PaymentRefundCreatePayload,
  PesapalCredentialRotatePayload,
  PesapalGatewayCreatePayload,
  PesapalGatewayReadiness,
  PesapalOperationsSummary,
  PesapalVerificationJob,
  ReconciliationUpdatePayload,
  StkPushInitiatePayload,
} from "@wiflow/types";

import { apiRequest, type ApiResult } from "@/lib/api-client";

export function listPayments(): Promise<ApiResult<PaymentRecord[]>> {
  return apiRequest<PaymentRecord[]>("/api/v1/payments");
}

export function listPaymentAllocations(
  paymentId: string
): Promise<ApiResult<PaymentAllocation[]>> {
  return apiRequest<PaymentAllocation[]>(`/api/v1/payments/${paymentId}/allocations`);
}

export function listGatewayAccounts(): Promise<ApiResult<GatewayAccount[]>> {
  return apiRequest<GatewayAccount[]>("/api/v1/payments/gateways");
}

export function registerGatewayAccount(
  payload: GatewayAccountCreatePayload
): Promise<ApiResult<GatewayAccountCreated>> {
  return apiRequest<GatewayAccountCreated>("/api/v1/payments/gateways", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function initiateStkPush(
  payload: StkPushInitiatePayload,
  idempotencyKey: string
): Promise<ApiResult<PaymentIntent>> {
  return apiRequest<PaymentIntent>("/api/v1/payments/stk-push", {
    method: "POST",
    idempotencyKey,
    body: JSON.stringify(payload),
  });
}

export function listPaymentReconciliations(params?: {
  status?: string;
  reconciliation_type?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<PaymentReconciliation[]>> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.reconciliation_type) qs.set("reconciliation_type", params.reconciliation_type);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return apiRequest<PaymentReconciliation[]>(
    `/api/v1/payments/reconciliations${query ? `?${query}` : ""}`
  );
}

export function updatePaymentReconciliation(
  reconciliationId: string,
  payload: ReconciliationUpdatePayload
): Promise<ApiResult<PaymentReconciliation>> {
  return apiRequest<PaymentReconciliation>(
    `/api/v1/payments/reconciliations/${reconciliationId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

export function reconcilePaymentIntent(
  intentId: string
): Promise<ApiResult<PaymentReconciliation>> {
  return apiRequest<PaymentReconciliation>(
    `/api/v1/payments/intents/${intentId}/reconcile`,
    {
      method: "POST",
    }
  );
}

export function recordManualReconciliation(
  payload: ManualReconciliationPayload
): Promise<ApiResult<PaymentReconciliation>> {
  return apiRequest<PaymentReconciliation>("/api/v1/payments/reconciliations/manual", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function recordPaymentRefund(
  paymentId: string,
  payload: PaymentRefundCreatePayload
): Promise<ApiResult<PaymentRefund>> {
  return apiRequest<PaymentRefund>(`/api/v1/payments/${paymentId}/refunds`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listPaymentOutbox(): Promise<ApiResult<PaymentOutboxEvent[]>> {
  return apiRequest<PaymentOutboxEvent[]>("/api/v1/payments/outbox");
}

// ---------------------------------------------------------------------------
// Pesapal API 3.0 Gateway & Operations Endpoints (M13.2–M13.3)
// ---------------------------------------------------------------------------

export function registerPesapalGateway(
  payload: PesapalGatewayCreatePayload
): Promise<ApiResult<GatewayAccountCreated>> {
  return apiRequest<GatewayAccountCreated>("/api/v1/payments/pesapal/gateways", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function registerPesapalGatewayIpn(
  gatewayAccountId: string
): Promise<ApiResult<GatewayAccount>> {
  return apiRequest<GatewayAccount>(
    `/api/v1/payments/pesapal/gateways/${gatewayAccountId}/register-ipn`,
    {
      method: "POST",
    }
  );
}

export function getPesapalGatewayReadiness(
  gatewayAccountId: string,
  probeCredentials = false
): Promise<ApiResult<PesapalGatewayReadiness>> {
  const qs = probeCredentials ? "?probe_credentials=true" : "";
  return apiRequest<PesapalGatewayReadiness>(
    `/api/v1/payments/pesapal/gateways/${gatewayAccountId}/readiness${qs}`
  );
}

export function rotatePesapalGatewayCredentials(
  gatewayAccountId: string,
  payload: PesapalCredentialRotatePayload
): Promise<ApiResult<GatewayAccount>> {
  return apiRequest<GatewayAccount>(
    `/api/v1/payments/pesapal/gateways/${gatewayAccountId}/rotate-credentials`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export function getPesapalOperationsSummary(): Promise<ApiResult<PesapalOperationsSummary>> {
  return apiRequest<PesapalOperationsSummary>("/api/v1/payments/pesapal/operations/summary");
}

export function listPesapalVerificationJobs(params?: {
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<PesapalVerificationJob[]>> {
  const qs = new URLSearchParams();
  if (params?.status && params.status !== "ALL") qs.set("status", params.status);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return apiRequest<PesapalVerificationJob[]>(
    `/api/v1/payments/pesapal/verification-jobs${query ? `?${query}` : ""}`
  );
}

export function listPesapalReversals(params?: {
  limit?: number;
  offset?: number;
}): Promise<ApiResult<PaymentRefund[]>> {
  const qs = new URLSearchParams();
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const query = qs.toString();
  return apiRequest<PaymentRefund[]>(
    `/api/v1/payments/pesapal/reversals${query ? `?${query}` : ""}`
  );
}
