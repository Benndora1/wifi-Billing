import type {
  AuthState,
  QueueChannelMetrics,
  SaasPlan,
  SessionSummary,
  TenantSummary,
  TenantWorkspace,
  WorkerHeartbeat,
} from "@wiflow/types";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { sanitizeNextPath } from "@/lib/auth-redirect";
import ResetPasswordPage from "../reset-password/page";
import OperationsPage from "./operations/page";
import PlatformAdminPage from "./platform/page";
import ReportsPage from "./reports/page";
import SettingsPage from "./settings/page";

const mockUseAuth = vi.fn();
const mockApiRequest = vi.fn();
const mockAuthApiRequest = vi.fn();
const mockSearchParamsGet = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/context/theme-context", () => ({
  useTheme: () => ({
    theme: "system",
    resolvedTheme: "light",
    setTheme: vi.fn(),
  }),
}));

vi.mock("@/lib/api-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-client")>();
  return {
    ...actual,
    apiRequest: (...args: unknown[]) => mockApiRequest(...args),
  };
});

vi.mock("@/lib/auth-api", () => ({
  apiRequest: (...args: unknown[]) => mockAuthApiRequest(...args),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => ({ get: (k: string) => mockSearchParamsGet(k) }),
  usePathname: () => "/dashboard",
}));

function makeAuth(overrides: Partial<AuthState> = {}): AuthState {
  return {
    user: {
      id: "u-1",
      email: "admin@savannah.co.ke",
      full_name: "Amina Otieno",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "sess-1",
    active_tenant_id: "t-1",
    active_membership_id: "m-1",
    permissions: ["tenants.read", "tenants.manage", "ops.read", "payments.read", "members.invite"],
    memberships: [
      {
        membership_id: "m-1",
        tenant_id: "t-1",
        tenant_name: "Savannah Fiber",
        tenant_slug: "savannah-fiber",
        status: "ACTIVE",
        roles: ["isp_owner"],
      },
    ],
    ...overrides,
  };
}

function makeWorkspace(): TenantWorkspace {
  return {
    tenant: {
      id: "t-1",
      name: "Savannah Fiber",
      slug: "savannah-fiber",
      status: "ACTIVE",
      country_code: "KE",
      currency_code: "KES",
      timezone: "Africa/Nairobi",
      created_at: "2026-01-01T00:00:00Z",
      subscription: null,
    },
    settings: {
      brand_name: "Savannah Fiber",
      support_email: "support@savannah.co.ke",
      support_phone_e164: "+254700000001",
      primary_color: "#0284C7",
      logo_url: "https://cdn.savannah.co.ke/logo.png",
      portal_welcome_message: "Welcome to Savannah Wi-Fi",
    },
    subscription: null,
  };
}

function mockAuthCtx(auth: AuthState, extra: Record<string, unknown> = {}) {
  return {
    auth,
    workspace: makeWorkspace(),
    loading: false,
    switchingTenant: false,
    error: null,
    hasPermission: (p: string) => auth.permissions.includes(p),
    hasAnyPermission: (ps: string[]) => ps.some((p) => auth.permissions.includes(p)),
    switchTenant: vi.fn(),
    refreshAuth: vi.fn(),
    refreshWorkspace: vi.fn().mockResolvedValue(undefined),
    logout: vi.fn().mockResolvedValue(undefined),
    ...extra,
  };
}

const TENANT_A: TenantSummary = {
  id: "tenant-1111",
  name: "Savannah Fiber",
  slug: "savannah-fiber",
  status: "ACTIVE",
  country_code: "KE",
  currency_code: "KES",
  timezone: "Africa/Nairobi",
  created_at: "2026-10-01T00:00:00Z",
  subscription: null,
};

const PLAN_PRO: SaasPlan = {
  id: "plan-pro",
  code: "pro-monthly",
  name: "Pro ISP Plan",
  description: "Up to 25 MikroTik routers",
  monthly_price: "15000.00",
  currency_code: "KES",
  max_routers: 25,
  max_active_subscribers: 5000,
  max_sites: 5,
  features_json: {},
  is_active: true,
};

const WORKER_A: WorkerHeartbeat = {
  id: "w-1",
  worker_name: "provisioning-worker-1",
  worker_type: "provisioning",
  hostname: "node-01",
  pid: 4242,
  status: "RUNNING",
  liveness_status: "ALIVE",
  execution_health: "HEALTHY",
  heartbeat_age_seconds: 4,
  started_at: "2026-12-01T00:00:00Z",
  last_heartbeat_at: "2026-12-02T12:00:00Z",
  last_successful_cycle_at: "2026-12-02T11:59:55Z",
  current_task: null,
  current_task_started_at: null,
  last_cycle_duration_ms: 85,
  last_processed_count: 14,
  consecutive_failures: 0,
  last_error: null,
};

const QUEUE_CHANNELS: QueueChannelMetrics[] = [
  {
    queue_name: "provisioning",
    pending: 4,
    processing: 1,
    failed: 0,
    dead_letter: 1,
    oldest_pending_age_seconds: 12,
    total_retries: 3,
    avg_latency_ms: 145,
    extra: {},
  },
  {
    queue_name: "outbox",
    pending: 0,
    processing: 0,
    failed: 0,
    dead_letter: 0,
    oldest_pending_age_seconds: null,
    total_retries: 0,
    avg_latency_ms: 32,
    extra: {},
  },
];

describe("M14.6 Platform Admin, Operations Queues, Reports, Settings & Auth", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockSearchParamsGet.mockReturnValue(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("blocks non-platform-admins from /dashboard/platform with zero platform API calls", () => {
    mockUseAuth.mockReturnValue(mockAuthCtx(makeAuth()));

    render(<PlatformAdminPage />);

    expect(screen.getByText("Access restricted")).toBeInTheDocument();
    expect(mockApiRequest).not.toHaveBeenCalled();
  });

  it("renders Platform Admin tabs, workers, and requires confirmation before tenant status change", async () => {
    const user = userEvent.setup();
    const adminAuth = makeAuth({
      user: { ...makeAuth().user, is_platform_admin: true },
    });
    mockUseAuth.mockReturnValue(mockAuthCtx(adminAuth));

    mockApiRequest.mockImplementation(async (path: string, init?: { method?: string }) => {
      if (path.startsWith("/api/v1/platform/tenants") && !init?.method) {
        return { ok: true, status: 200, data: [TENANT_A], error: null, errorCode: null };
      }
      if (path === "/api/v1/platform/saas-plans") {
        return { ok: true, status: 200, data: [PLAN_PRO], error: null, errorCode: null };
      }
      if (path === "/api/v1/ops/workers") {
        return { ok: true, status: 200, data: [WORKER_A], error: null, errorCode: null };
      }
      if (path === `/api/v1/platform/tenants/${TENANT_A.id}/status` && init?.method === "PATCH") {
        return {
          ok: true,
          status: 200,
          data: { ...TENANT_A, status: "SUSPENDED" },
          error: null,
          errorCode: null,
        };
      }
      return { ok: true, status: 200, data: [], error: null, errorCode: null };
    });

    render(<PlatformAdminPage />);

    await waitFor(() => {
      expect(screen.getByText("Savannah Fiber")).toBeInTheDocument();
    });

    // Switch to Background Workers tab
    await user.click(screen.getByRole("tab", { name: /Background Workers/i }));
    expect(screen.getByText("provisioning-worker-1")).toBeInTheDocument();

    // Switch back to Tenants and open Status modal -> ConfirmDialog
    await user.click(screen.getByRole("tab", { name: /ISP Tenants/i }));
    await user.click(screen.getByRole("button", { name: /^Status$/i }));

    await user.selectOptions(screen.getByLabelText(/Target Status/i), "SUSPENDED");
    await user.type(screen.getByLabelText(/Audit Reason/i), "Non-payment suspension");
    await user.click(screen.getByRole("button", { name: /Update Status/i }));

    // ConfirmDialog must appear before PATCH is sent
    expect(screen.getByText(/Confirm tenant status change/i)).toBeInTheDocument();
    expect(mockApiRequest).not.toHaveBeenCalledWith(
      `/api/v1/platform/tenants/${TENANT_A.id}/status`,
      expect.anything()
    );

    await user.click(screen.getByRole("button", { name: /Confirm Status/i }));
    await waitFor(() => {
      expect(mockApiRequest).toHaveBeenCalledWith(
        `/api/v1/platform/tenants/${TENANT_A.id}/status`,
        expect.objectContaining({ method: "PATCH" })
      );
    });
  });

  it("loads tenant Queue Health tab on OperationsPage when selected", async () => {
    const user = userEvent.setup();
    mockUseAuth.mockReturnValue(mockAuthCtx(makeAuth()));

    mockApiRequest.mockImplementation(async (path: string) => {
      if (path === "/api/v1/ops/reconciliation/summary") {
        return {
          ok: true,
          status: 200,
          data: {
            tenant_id: "t-1",
            evaluated_at: "2026-12-02T12:00:00Z",
            total_findings: 0,
            open_findings: 0,
            acknowledged_findings: 0,
            resolved_findings: 0,
            dismissed_findings: 0,
            open_by_severity: {},
            open_by_classification: {},
            open_by_rule_code: {},
            latest_run: null,
          },
          error: null,
          errorCode: null,
        };
      }
      if (path === "/api/v1/ops/recovery/summary") {
        return {
          ok: true,
          status: 200,
          data: {
            tenant_id: "t-1",
            total_operations: 0,
            by_status: {},
            by_action_type: {},
            circuit_breaker_open: false,
          },
          error: null,
          errorCode: null,
        };
      }
      if (path === "/api/v1/ops/jobs/stuck") {
        return {
          ok: true,
          status: 200,
          data: { tenant_id: "t-1", evaluated_at: "2026-12-02T12:00:00Z", items: [] },
          error: null,
          errorCode: null,
        };
      }
      if (path === "/api/v1/ops/queues") {
        return {
          ok: true,
          status: 200,
          data: {
            tenant_id: "t-1",
            evaluated_at: "2026-12-02T12:00:00Z",
            queues: QUEUE_CHANNELS,
          },
          error: null,
          errorCode: null,
        };
      }
      return { ok: true, status: 200, data: [], error: null, errorCode: null };
    });

    render(<OperationsPage />);

    const queuesTab = await screen.findByRole("tab", { name: /Queue Health/i });
    await user.click(queuesTab);

    await waitFor(() => {
      expect(screen.getByText("provisioning")).toBeInTheDocument();
      expect(screen.getByText("outbox")).toBeInTheDocument();
    });
    expect(mockApiRequest).toHaveBeenCalledWith("/api/v1/ops/queues");
  });

  it("separates currencies on ReportsPage and skips analytics fetch without payments.read", async () => {
    const user = userEvent.setup();
    mockUseAuth.mockReturnValue(mockAuthCtx(makeAuth()));

    mockApiRequest.mockImplementation(async (path: string) => {
      if (path === "/api/v1/analytics/overview") {
        return {
          ok: true,
          status: 200,
          data: {
            tenant_id: "t-1",
            timezone: "Africa/Nairobi",
            default_currency_code: "KES",
            window_start_date: "2026-11-02",
            window_end_date: "2026-12-02",
            generated_at: "2026-12-02T12:00:00Z",
            customers: { total: 100, active: 85, suspended: 5, closed: 10, registered: 90, guest: 10 },
            subscriptions: {
              total: 80,
              active: 60,
              suspended: 5,
              expired: 10,
              pending_activation: 2,
              ready_for_first_use: 1,
              scheduled: 2,
              revoked: 0,
              cancelled: 0,
            },
            revenue_by_currency: [
              {
                currency_code: "KES",
                confirmed_gross_revenue: "50000.00",
                refunds_total: "2000.00",
                net_revenue: "48000.00",
                confirmed_payment_count: 40,
                refund_count: 1,
                underpaid_settled_amount: "0.00",
                overpayment_credit_amount: "0.00",
              },
              {
                currency_code: "USD",
                confirmed_gross_revenue: "300.00",
                refunds_total: "0.00",
                net_revenue: "300.00",
                confirmed_payment_count: 3,
                refund_count: 0,
                underpaid_settled_amount: "0.00",
                overpayment_credit_amount: "0.00",
              },
            ],
            payment_intents: {
              total: 45,
              confirmed: 43,
              pending_confirmation: 1,
              failed: 1,
              expired: 0,
              reconciliation_required: 0,
              created_or_initiating: 0,
            },
            open_reconciliations_count: 0,
            daily_revenue_trends: [
              {
                date: "2026-12-01",
                currency_code: "KES",
                confirmed_gross_revenue: "25000.00",
                refunds_total: "0.00",
                net_revenue: "25000.00",
                confirmed_payment_count: 20,
              },
              {
                date: "2026-12-01",
                currency_code: "USD",
                confirmed_gross_revenue: "300.00",
                refunds_total: "0.00",
                net_revenue: "300.00",
                confirmed_payment_count: 3,
              },
            ],
            daily_activity_trends: [
              { date: "2026-12-01", new_customers: 4, subscription_activations: 12 },
            ],
            definitions: {},
          },
          error: null,
          errorCode: null,
        };
      }
      return { ok: true, status: 200, data: null, error: null, errorCode: null };
    });

    const { unmount } = render(<ReportsPage />);

    await waitFor(() => {
      expect(screen.getAllByText(/KES 48,000\.00/).length).toBeGreaterThan(0);
    });
    // Switch currency selector to USD
    await user.click(screen.getByRole("button", { name: /^USD$/i }));
    expect(screen.getAllByText(/USD 300\.00/).length).toBeGreaterThan(0);
    unmount();

    // Without payments.read, analytics endpoint must NOT be called
    mockApiRequest.mockClear();
    mockUseAuth.mockReturnValue(mockAuthCtx(makeAuth({ permissions: ["tenants.read"] })));
    render(<ReportsPage />);
    expect(mockApiRequest).not.toHaveBeenCalledWith(
      "/api/v1/analytics/overview",
      expect.anything()
    );
  });

  it("supports logo_url/portal_welcome_message, staff invitation gate, and confirmed Revoke All Sessions on SettingsPage", async () => {
    const user = userEvent.setup();
    const logoutMock = vi.fn().mockResolvedValue(undefined);
    mockUseAuth.mockReturnValue(mockAuthCtx(makeAuth(), { logout: logoutMock }));

    const sessions: SessionSummary[] = [
      {
        id: "sess-1",
        active_tenant_id: "t-1",
        is_current: true,
        ip_address: "196.201.214.10",
        user_agent: "Chrome",
        created_at: "2026-12-02T08:00:00Z",
        last_seen_at: "2026-12-02T12:00:00Z",
      },
    ];

    mockApiRequest.mockImplementation(async (path: string, init?: { method?: string }) => {
      if (path === "/api/v1/auth/sessions") {
        return { ok: true, status: 200, data: sessions, error: null, errorCode: null };
      }
      if (path === "/api/v1/tenants/me/settings" && init?.method === "PATCH") {
        return { ok: true, status: 200, data: makeWorkspace().settings, error: null, errorCode: null };
      }
      if (path === "/api/v1/auth/invitations" && init?.method === "POST") {
        return {
          ok: true,
          status: 201,
          data: {
            id: "inv-1",
            tenant_id: "t-1",
            email: "tech@savannah.co.ke",
            role_code: "network_admin",
            expires_at: "2026-12-09T12:00:00Z",
          },
          error: null,
          errorCode: null,
        };
      }
      if (path === "/api/v1/auth/sessions/revoke-all" && init?.method === "POST") {
        return { ok: true, status: 200, data: { message: "Revoked all" }, error: null, errorCode: null };
      }
      return { ok: true, status: 200, data: null, error: null, errorCode: null };
    });

    render(<SettingsPage />);

    // Save branding including logo_url and portal_welcome_message
    const logoInput = screen.getByLabelText(/Brand logo URL/i);
    await user.clear(logoInput);
    await user.type(logoInput, "https://cdn.savannah.co.ke/new-logo.png");
    await user.click(screen.getByRole("button", { name: /Save settings/i }));

    await waitFor(() => {
      expect(mockApiRequest).toHaveBeenCalledWith(
        "/api/v1/tenants/me/settings",
        expect.objectContaining({
          method: "PATCH",
          body: expect.stringContaining("new-logo.png"),
        })
      );
    });

    // Staff invitation
    await user.type(screen.getByLabelText(/Staff email/i), "tech@savannah.co.ke");
    await user.selectOptions(screen.getByLabelText(/^Role$/i), "network_admin");
    await user.click(screen.getByRole("button", { name: /Send invitation/i }));
    await waitFor(() => {
      expect(screen.getByText(/Invitation issued to tech@savannah\.co\.ke/i)).toBeInTheDocument();
    });

    // Revoke all sessions requires confirmation
    await user.click(screen.getByRole("button", { name: /Revoke All Sessions/i }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText(/Revoke all active sessions/i)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: /Revoke all sessions/i }));

    await waitFor(() => {
      expect(mockApiRequest).toHaveBeenCalledWith("/api/v1/auth/sessions/revoke-all", {
        method: "POST",
      });
      expect(logoutMock).toHaveBeenCalled();
    });
  });

  it("sanitizes ?next= redirects safely and prefills ?token= on ResetPasswordPage", async () => {
    const user = userEvent.setup();

    expect(sanitizeNextPath("/dashboard/payments?tab=pesapal")).toBe(
      "/dashboard/payments?tab=pesapal"
    );
    expect(sanitizeNextPath("https://evil.example/phish")).toBe("/dashboard");
    expect(sanitizeNextPath("//evil.example/phish")).toBe("/dashboard");
    expect(sanitizeNextPath("/\\evil.example")).toBe("/dashboard");
    expect(sanitizeNextPath("/login?next=/dashboard")).toBe("/dashboard");

    mockSearchParamsGet.mockImplementation((k: string) =>
      k === "token" ? "reset-token-xyz" : null
    );
    render(<ResetPasswordPage />);

    expect(screen.getByLabelText(/Reset token/i)).toHaveValue("reset-token-xyz");
    await user.type(screen.getByLabelText(/^New password$/i), "StrongPass123!");
    await user.type(screen.getByLabelText(/Confirm new password/i), "MismatchPass123!");
    await user.click(screen.getByRole("button", { name: /Update password/i }));

    expect(screen.getByText(/Passwords do not match/i)).toBeInTheDocument();
    expect(mockAuthApiRequest).not.toHaveBeenCalled();
  });
});
