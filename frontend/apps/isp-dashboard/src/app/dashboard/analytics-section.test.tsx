import type { AuthState } from "@wiflow/types";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ApiResult } from "@/lib/api-client";
import type { AnalyticsOverviewResponse } from "@/types/analytics";

import DashboardOverviewPage from "./page";

const mockUseAuth = vi.fn();
const mockFetchDashboard = vi.fn();
const mockFetchAnalytics = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/dashboard", () => ({
  fetchExecutiveDashboardData: () => mockFetchDashboard(),
}));

vi.mock("@/lib/api/analytics", () => ({
  fetchAnalyticsOverview: () => mockFetchAnalytics(),
}));

vi.mock("@/lib/api/payments", () => ({
  listPayments: vi.fn().mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null }),
}));

vi.mock("@/lib/api/subscriptions", () => ({
  listSubscriptions: vi.fn().mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null }),
}));

function makeAuth(overrides: Partial<AuthState> = {}): AuthState {
  return {
    user: {
      id: "u-1",
      email: "owner@savannah.co.ke",
      full_name: "Amina Otieno",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "sess-1",
    active_tenant_id: "t-1",
    active_membership_id: "m-1",
    permissions: ["tenants.read", "ops.read", "payments.read"],
    memberships: [],
    ...overrides,
  } as AuthState;
}

function mockAuth(auth: AuthState) {
  mockUseAuth.mockReturnValue({
    auth,
    workspace: null,
    loading: false,
    switchingTenant: false,
    error: null,
    hasPermission: (p: string) => auth.permissions.includes(p),
    hasAnyPermission: (ps: string[]) => ps.some((p) => auth.permissions.includes(p)),
    switchTenant: vi.fn(),
    refreshAuth: vi.fn(),
    refreshWorkspace: vi.fn(),
    logout: vi.fn(),
  });
}

function makeAnalytics(
  tenantId: string,
  overrides: Partial<AnalyticsOverviewResponse> = {},
): AnalyticsOverviewResponse {
  return {
    tenant_id: tenantId,
    timezone: "Africa/Nairobi",
    default_currency_code: "KES",
    window_start_date: "2026-11-01",
    window_end_date: "2026-11-28",
    generated_at: "2026-11-28T12:00:00Z",
    customers: { total: 100, active: 80, suspended: 10, closed: 5, registered: 95, guest: 5 },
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
        currency_code: "KES",
        confirmed_gross_revenue: 150000,
        refunds_total: 5000,
        net_revenue: 145000,
        confirmed_payment_count: 200,
        refund_count: 5,
        underpaid_settled_amount: 0,
        overpayment_credit_amount: 0,
      },
      {
        currency_code: "USD",
        confirmed_gross_revenue: 1200,
        refunds_total: 0,
        net_revenue: 1200,
        confirmed_payment_count: 12,
        refund_count: 0,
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
    open_reconciliations_count: 4,
    daily_revenue_trends: [],
    daily_activity_trends: [],
    definitions: {},
    ...overrides,
  };
}

function ok(data: AnalyticsOverviewResponse): ApiResult<AnalyticsOverviewResponse> {
  return { ok: true, status: 200, data, error: null, errorCode: null };
}

function fail(message: string): ApiResult<AnalyticsOverviewResponse> {
  return { ok: false, status: 503, data: null, error: message, errorCode: "API_ERROR" };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

/** Executive snapshot whose endpoints all report failure, keeping these tests independent of it. */
function failedExecutiveSnapshot() {
  const bad = { ok: false, status: 503, data: null, error: "down", errorCode: "API_ERROR" };
  return {
    network: bad,
    reconciliation: bad,
    jobs: bad,
    recovery: bad,
    unhealthyRouters: bad,
    openFindings: bad,
    activeIncidents: bad,
  };
}

describe("Analytics overview section on the executive dashboard (M12.12-C3)", () => {
  afterEach(() => {
    vi.clearAllMocks();
    mockFetchDashboard.mockReset();
    mockFetchAnalytics.mockReset();
  });

  it("shows a loading state, then renders currency-specific revenue", async () => {
    mockAuth(makeAuth());
    mockFetchDashboard.mockResolvedValue(failedExecutiveSnapshot());
    const pending = deferred<ApiResult<AnalyticsOverviewResponse>>();
    mockFetchAnalytics.mockReturnValueOnce(pending.promise);

    render(<DashboardOverviewPage />);

    expect(screen.getByText("Business Intelligence Overview")).toBeInTheDocument();
    expect(screen.getByLabelText("Loading analytics")).toBeInTheDocument();

    await act(async () => {
      pending.resolve(ok(makeAnalytics("t-1")));
    });

    await waitFor(() => {
      expect(screen.getByText("Revenue (KES)")).toBeInTheDocument();
    });
    expect(screen.queryByLabelText("Loading analytics")).not.toBeInTheDocument();
    expect(screen.getByText("Revenue (USD)")).toBeInTheDocument();
    expect(screen.getByText("KES 145,000.00")).toBeInTheDocument();
    expect(screen.getByText("$1,200.00")).toBeInTheDocument();
    expect(screen.getByText("100 total")).toBeInTheDocument();
    expect(screen.getByText("120 total")).toBeInTheDocument();
    expect(screen.getByText("Open Reconciliations")).toBeInTheDocument();
    expect(screen.getByText("Daily Revenue Trend")).toBeInTheDocument();
    expect(screen.getByText("No revenue trend data")).toBeInTheDocument();
    expect(mockFetchAnalytics).toHaveBeenCalledTimes(1);
  });

  it("does not request analytics without payments.read", async () => {
    mockAuth(makeAuth({ permissions: ["tenants.read", "ops.read"] }));
    mockFetchDashboard.mockResolvedValue(failedExecutiveSnapshot());

    render(<DashboardOverviewPage />);

    await waitFor(() => expect(mockFetchDashboard).toHaveBeenCalled());
    expect(mockFetchAnalytics).not.toHaveBeenCalled();
    expect(screen.queryByText("Business Intelligence Overview")).not.toBeInTheDocument();
  });

  it("shows an error state and recovers on retry", async () => {
    const user = userEvent.setup();
    mockAuth(makeAuth({ permissions: ["tenants.read", "payments.read"] }));
    mockFetchAnalytics
      .mockResolvedValueOnce(fail("Analytics unavailable"))
      .mockResolvedValueOnce(ok(makeAnalytics("t-1")));

    render(<DashboardOverviewPage />);

    await waitFor(() => {
      expect(screen.getByText("Analytics unavailable")).toBeInTheDocument();
    });
    expect(screen.getByText("Analytics could not be loaded")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => {
      expect(screen.getByText("Revenue (KES)")).toBeInTheDocument();
    });
    expect(screen.queryByText("Analytics unavailable")).not.toBeInTheDocument();
    expect(mockFetchAnalytics).toHaveBeenCalledTimes(2);
  });

  it("renders explicit empty states when there is no revenue or trend data", async () => {
    mockAuth(makeAuth({ permissions: ["tenants.read", "payments.read"] }));
    mockFetchAnalytics.mockResolvedValueOnce(
      ok(makeAnalytics("t-1", { revenue_by_currency: [] })),
    );

    render(<DashboardOverviewPage />);

    await waitFor(() => {
      expect(screen.getByText("No revenue data")).toBeInTheDocument();
    });
    expect(screen.getByText("No activity data")).toBeInTheDocument();
  });

  it("hides the previous tenant's analytics immediately when the tenant changes", async () => {
    mockAuth(makeAuth({ active_tenant_id: "t-1", permissions: ["tenants.read", "payments.read"] }));
    const second = deferred<ApiResult<AnalyticsOverviewResponse>>();
    mockFetchAnalytics
      .mockResolvedValueOnce(
        ok(makeAnalytics("t-1", { customers: { total: 111, active: 1, suspended: 0, closed: 0, registered: 1, guest: 0 } })),
      )
      .mockReturnValueOnce(second.promise);

    const { rerender } = render(<DashboardOverviewPage />);
    await waitFor(() => {
      expect(screen.getByText("111 total")).toBeInTheDocument();
    });

    mockAuth(makeAuth({ active_tenant_id: "t-2", permissions: ["tenants.read", "payments.read"] }));
    rerender(<DashboardOverviewPage />);

    expect(screen.queryByText("111 total")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Loading analytics")).toBeInTheDocument();

    await act(async () => {
      second.resolve(
        ok(makeAnalytics("t-2", { customers: { total: 222, active: 2, suspended: 0, closed: 0, registered: 2, guest: 0 } })),
      );
    });

    await waitFor(() => {
      expect(screen.getByText("222 total")).toBeInTheDocument();
    });
    expect(screen.queryByText("111 total")).not.toBeInTheDocument();
    expect(mockFetchAnalytics).toHaveBeenCalledTimes(2);
  });

  it("ignores a delayed response from a previous tenant after switching", async () => {
    mockAuth(makeAuth({ active_tenant_id: "t-1", permissions: ["tenants.read", "payments.read"] }));
    const first = deferred<ApiResult<AnalyticsOverviewResponse>>();
    const second = deferred<ApiResult<AnalyticsOverviewResponse>>();
    mockFetchAnalytics.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);

    const { rerender } = render(<DashboardOverviewPage />);

    mockAuth(makeAuth({ active_tenant_id: "t-2", permissions: ["tenants.read", "payments.read"] }));
    rerender(<DashboardOverviewPage />);

    // Current tenant (t-2) answers first.
    await act(async () => {
      second.resolve(
        ok(makeAnalytics("t-2", { customers: { total: 222, active: 2, suspended: 0, closed: 0, registered: 2, guest: 0 } })),
      );
    });
    await waitFor(() => {
      expect(screen.getByText("222 total")).toBeInTheDocument();
    });

    // The earlier tenant (t-1) answers late and must not overwrite t-2.
    await act(async () => {
      first.resolve(
        ok(makeAnalytics("t-1", { customers: { total: 111, active: 1, suspended: 0, closed: 0, registered: 1, guest: 0 } })),
      );
    });
    expect(screen.getByText("222 total")).toBeInTheDocument();
    expect(screen.queryByText("111 total")).not.toBeInTheDocument();
  });

  it("ignores a superseded request even when it belongs to the now-active tenant", async () => {
    // t-1 -> t-2 -> t-1: the first t-1 response is stale but carries the active tenant id,
    // so only the request-id guard (not the tenant tag) can reject it.
    const permissions = ["tenants.read", "payments.read"];
    mockAuth(makeAuth({ active_tenant_id: "t-1", permissions }));
    const a = deferred<ApiResult<AnalyticsOverviewResponse>>();
    const b = deferred<ApiResult<AnalyticsOverviewResponse>>();
    const c = deferred<ApiResult<AnalyticsOverviewResponse>>();
    mockFetchAnalytics
      .mockReturnValueOnce(a.promise)
      .mockReturnValueOnce(b.promise)
      .mockReturnValueOnce(c.promise);

    const { rerender } = render(<DashboardOverviewPage />);
    mockAuth(makeAuth({ active_tenant_id: "t-2", permissions }));
    rerender(<DashboardOverviewPage />);
    mockAuth(makeAuth({ active_tenant_id: "t-1", permissions }));
    rerender(<DashboardOverviewPage />);

    await act(async () => {
      a.resolve(
        ok(makeAnalytics("t-1", { customers: { total: 111, active: 1, suspended: 0, closed: 0, registered: 1, guest: 0 } })),
      );
    });
    expect(screen.queryByText("111 total")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Loading analytics")).toBeInTheDocument();

    await act(async () => {
      c.resolve(
        ok(makeAnalytics("t-1", { customers: { total: 333, active: 3, suspended: 0, closed: 0, registered: 3, guest: 0 } })),
      );
    });
    await waitFor(() => {
      expect(screen.getByText("333 total")).toBeInTheDocument();
    });
    expect(screen.queryByText("111 total")).not.toBeInTheDocument();
    expect(mockFetchAnalytics).toHaveBeenCalledTimes(3);
  });

  it("disables the refresh button while analytics are loading", async () => {
    mockAuth(makeAuth({ permissions: ["tenants.read", "payments.read"] }));
    const pending = deferred<ApiResult<AnalyticsOverviewResponse>>();
    mockFetchAnalytics.mockReturnValueOnce(pending.promise);

    render(<DashboardOverviewPage />);
    expect(screen.getByRole("button", { name: /refresh analytics/i })).toBeDisabled();

    await act(async () => {
      pending.resolve(ok(makeAnalytics("t-1")));
    });
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /refresh analytics/i })).toBeEnabled();
    });
  });

  it("does not update state or throw when a response arrives after unmount", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    mockAuth(makeAuth({ permissions: ["tenants.read", "payments.read"] }));
    const pending = deferred<ApiResult<AnalyticsOverviewResponse>>();
    mockFetchAnalytics.mockReturnValueOnce(pending.promise);

    const { unmount } = render(<DashboardOverviewPage />);
    unmount();

    await act(async () => {
      pending.resolve(ok(makeAnalytics("t-1")));
    });

    expect(mockFetchAnalytics).toHaveBeenCalledTimes(1);
    expect(errorSpy).not.toHaveBeenCalled();
    errorSpy.mockRestore();
  });

  it("preserves last-known-good analytics data when a manual refresh fails", async () => {
    const user = userEvent.setup();
    mockAuth(makeAuth({ permissions: ["tenants.read", "payments.read"] }));
    mockFetchAnalytics
      .mockResolvedValueOnce(ok(makeAnalytics("t-1")))
      .mockResolvedValueOnce(fail("Temporary analytics timeout"))
      .mockResolvedValueOnce(
        ok(
          makeAnalytics("t-1", {
            customers: { total: 105, active: 85, suspended: 10, closed: 5, registered: 100, guest: 5 },
          }),
        ),
      );

    render(<DashboardOverviewPage />);
    await waitFor(() => {
      expect(screen.getByText("100 total")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /refresh analytics/i }));

    await waitFor(() => {
      expect(
        screen.getByText("Analytics refresh failed — showing last loaded data"),
      ).toBeInTheDocument();
    });
    expect(screen.getByText("Temporary analytics timeout")).toBeInTheDocument();
    // Previously loaded KPIs remain visible alongside the non-destructive error banner.
    expect(screen.getByText("100 total")).toBeInTheDocument();
    expect(screen.getByText("KES 145,000.00")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => {
      expect(screen.getByText("105 total")).toBeInTheDocument();
    });
    expect(screen.queryByText("Temporary analytics timeout")).not.toBeInTheDocument();
  });

  it("renders per-currency daily revenue trends and daily activity trends meaningfully", async () => {
    mockAuth(makeAuth({ permissions: ["tenants.read", "payments.read"] }));
    mockFetchAnalytics.mockResolvedValueOnce(
      ok(
        makeAnalytics("t-1", {
          daily_revenue_trends: [
            {
              date: "2026-11-27",
              currency_code: "KES",
              confirmed_gross_revenue: "10000.00",
              refunds_total: "500.00",
              net_revenue: "9500.00",
              confirmed_payment_count: 14,
            },
            {
              date: "2026-11-28",
              currency_code: "USD",
              confirmed_gross_revenue: "300.00",
              refunds_total: "0.00",
              net_revenue: "300.00",
              confirmed_payment_count: 3,
            },
          ],
          daily_activity_trends: [
            { date: "2026-11-27", new_customers: 4, subscription_activations: 6 },
            { date: "2026-11-28", new_customers: 7, subscription_activations: 9 },
          ],
        }),
      ),
    );

    render(<DashboardOverviewPage />);

    await waitFor(() => {
      expect(screen.getAllByText("KES 9,500.00").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getAllByText("$300.00").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/30-day totals: 11 new customers · 15 activations/i)).toBeInTheDocument();
    expect(screen.getAllByText("2026-11-28").length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText("2026-11-27").length).toBeGreaterThanOrEqual(2);
  });
});
