import { apiRequest, type ApiRequestOptions, type ApiResult } from "@/lib/api-client";
import type { AnalyticsOverviewResponse } from "@/types/analytics";

/**
 * Fetch the tenant-scoped analytics overview (GET /api/v1/analytics/overview).
 * Returns an ApiResult wrapping the typed response; requires the payments.read permission.
 */
export async function fetchAnalyticsOverview(
  options?: ApiRequestOptions,
): Promise<ApiResult<AnalyticsOverviewResponse>> {
  return apiRequest<AnalyticsOverviewResponse>("/api/v1/analytics/overview", {
    method: "GET",
    ...(options || {}),
  });
}
