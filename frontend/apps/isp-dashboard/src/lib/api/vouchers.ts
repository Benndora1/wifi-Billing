import type {
  VoucherBatch,
  VoucherBatchCreatePayload,
  VoucherBatchCreateResponse,
  VoucherSummary,
} from "@wiflow/types";

import { apiRequest, type ApiResult } from "@/lib/api-client";

export function listVoucherBatches(): Promise<ApiResult<VoucherBatch[]>> {
  return apiRequest<VoucherBatch[]>("/api/v1/vouchers/batches");
}

export function createVoucherBatch(
  payload: VoucherBatchCreatePayload
): Promise<ApiResult<VoucherBatchCreateResponse>> {
  return apiRequest<VoucherBatchCreateResponse>("/api/v1/vouchers/batches", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listBatchVouchers(batchId: string): Promise<ApiResult<VoucherSummary[]>> {
  return apiRequest<VoucherSummary[]>(`/api/v1/vouchers/batches/${batchId}/vouchers`);
}

export function revokeVoucher(voucherId: string): Promise<ApiResult<VoucherSummary>> {
  return apiRequest<VoucherSummary>(`/api/v1/vouchers/${voucherId}/revoke`, {
    method: "POST",
  });
}
