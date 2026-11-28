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

export function listPaymentReconciliations(): Promise<ApiResult<PaymentReconciliation[]>> {
  return apiRequest<PaymentReconciliation[]>("/api/v1/payments/reconciliations");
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
