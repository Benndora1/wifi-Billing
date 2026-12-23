import { vi, describe, it, expect, afterEach } from "vitest";

import { fetchAnalyticsOverview } from "@/lib/api/analytics";
import type { ApiResult } from "@/lib/api-client";
import type { AnalyticsOverviewResponse } from "@/types/analytics";

// Mock the shared apiRequest function used by the analytics client
vi.mock("@/lib/api-client", () => ({
  apiRequest: vi.fn(),
}));

// Helper to get the mocked function with proper typing for Vitest
import { apiRequest } from "@/lib/api-client";

const dummyResponse: AnalyticsOverviewResponse = {
  tenant_id: "00000000-0000-0000-0000-000000000000",
  timezone: "UTC",
  default_currency_code: "USD",
  window_start_date: "2024-01-01",
  window_end_date: "2024-01-31",
  generated_at: "2024-02-01T00:00:00Z",
  customers: {
    total: 100,
    active: 80,
    suspended: 10,
    closed: 5,
    registered: 95,
    guest: 5,
  },
  subscriptions: {
    total: 120,
    active: 90,
    suspended: 5,
    expired: 10,
    pending_activation: 5,
    ready_for_first_use: 2,
    scheduled: 3,
    revoked: 1,
    cancelled: 4,
  },
  revenue_by_currency: [
    {
      currency_code: "USD",
      confirmed_gross_revenue: 12345.67,
      refunds_total: 123.45,
      net_revenue: 12222.22,
      confirmed_payment_count: 200,
      refund_count: 5,
      underpaid_settled_amount: 0,
      overpayment_credit_amount: 0,
    },
  ],
  payment_intents: {
    total: 210,
    confirmed: 190,
    pending_confirmation: 10,
    failed: 5,
    expired: 2,
    reconciliation_required: 3,
    created_or_initiating: 0,
  },
  open_reconciliations_count: 2,
  daily_revenue_trends: [
    {
      date: "2024-01-01",
      currency_code: "USD",
      confirmed_gross_revenue: 500,
      refunds_total: 10,
      net_revenue: 490,
      confirmed_payment_count: 8,
    },
  ],
  daily_activity_trends: [
    {
      date: "2024-01-01",
      new_customers: 3,
      subscription_activations: 4,
    },
  ],
  definitions: {},
};

afterEach(() => {
  vi.clearAllMocks();
});

describe("fetchAnalyticsOverview", () => {
  it("returns a successful ApiResult with typed data", async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({
      ok: true,
      status: 200,
      data: dummyResponse,
      error: null,
      errorCode: null,
    } as ApiResult<AnalyticsOverviewResponse>);

    const result = await fetchAnalyticsOverview();
    expect(result.ok).toBe(true);
    expect(result.status).toBe(200);
    expect(result.data).toEqual(dummyResponse);
    expect(result.error).toBeNull();
    expect(apiRequest).toHaveBeenCalledWith(
      "/api/v1/analytics/overview",
      expect.objectContaining({ method: "GET" })
    );
  });

  it("propagates API errors correctly", async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({
      ok: false,
      status: 500,
      data: null,
      error: "Internal Server Error",
      errorCode: "API_ERROR",
    } as ApiResult<AnalyticsOverviewResponse>);

    const result = await fetchAnalyticsOverview();
    expect(result.ok).toBe(false);
    expect(result.status).toBe(500);
    expect(result.data).toBeNull();
    expect(result.error).toBe("Internal Server Error");
    expect(result.errorCode).toBe("API_ERROR");
  });

  it("handles network failures gracefully", async () => {
    vi.mocked(apiRequest).mockResolvedValueOnce({
      ok: false,
      status: 0,
      data: null,
      error: "Unable to reach the WiFiFlow API. Please check your connection.",
      errorCode: "NETWORK_ERROR",
    } as ApiResult<AnalyticsOverviewResponse>);

    const result = await fetchAnalyticsOverview();
    expect(result.ok).toBe(false);
    expect(result.status).toBe(0);
    expect(result.error).toContain("Unable to reach");
    expect(result.errorCode).toBe("NETWORK_ERROR");
  });
});
