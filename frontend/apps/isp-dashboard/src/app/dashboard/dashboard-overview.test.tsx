import type {
  AuthState,
  JobsSummary,
  MonitoredRoutersPage,
  NetworkFleetSummary,
  OperationalIncident,
  ReconciliationFinding,
  ReconciliationSummary,
  RecoverySummary,
  TenantWorkspace,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DashboardShell } from "@/components/layout/dashboard-shell";

import DashboardOverviewPage from "./page";
import ReportsPage from "./reports/page";

const mockUseAuth = vi.fn();
const mockFetchDashboard = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/dashboard", () => ({
  fetchExecutiveDashboardData: () => mockFetchDashboard(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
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
    permissions: ["tenants.read", "ops.read", "network.routers.read"],
    memberships: [
      {
        membership_id: "m-1",
        tenant_id: "t-1",
        tenant_name: "Savannah Fiber",
        tenant_slug: "savannah-fiber",
        status: "ACTIVE",
        roles: ["isp_owner"],
      },
      {
        membership_id: "m-2",
        tenant_id: "t-2",
        tenant_name: "Rift Broadband",
        tenant_slug: "rift-broadband",
        status: "ACTIVE",
        roles: ["isp_owner"],
      },
    ],
    ...overrides,
  };
}

function makeWorkspace(tenantId = "t-1", name = "Savannah Fiber"): TenantWorkspace {
  return {
    tenant: {
      id: tenantId,
      name,
      slug: name.toLowerCase().replace(/\s+/g, "-"),
      country_code: "KE",
      currency_code: "KES",
      timezone: "Africa/Nairobi",
      status: "ACTIVE",
      created_at: "2026-11-28T00:00:00Z",
      subscription: null,
    },
    settings: {
      brand_name: name,
      support_email: "support@savannah.co.ke",
      support_phone_e164: "+254700000001",
      primary_color: "#0284C7",
      logo_url: null,
      portal_welcome_message: null,
    },
    subscription: null,
  };
}

function makeHealthySnapshot(activeSessions = 142): {
  network: { ok: true; status: number; data: NetworkFleetSummary; error: null; errorCode: null };
  reconciliation: {
    ok: true;
    status: number;
    data: ReconciliationSummary;
    error: null;
    errorCode: null;
  };
  jobs: { ok: true; status: number; data: JobsSummary; error: null; errorCode: null };
  recovery: { ok: true; status: number; data: RecoverySummary; error: null; errorCode: null };
  unhealthyRouters: {
    ok: true;
    status: number;
    data: MonitoredRoutersPage;
    error: null;
    errorCode: null;
  };
  openFindings: {
    ok: true;
    status: number;
    data: ReconciliationFinding[];
    error: null;
    errorCode: null;
  };
  activeIncidents: {
    ok: true;
    status: number;
    data: OperationalIncident[];
    error: null;
    errorCode: null;
  };
} {
  return {
    network: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: {
        tenant_id: "t-1",
        evaluated_at: "2026-11-28T12:00:00Z",
        overall_status: "DEGRADED",
        total_routers: 10,
        online_routers: 9,
        degraded_routers: 1,
        offline_routers: 0,
        registered_routers: 0,
        maintenance_routers: 0,
        stale_health_check_routers: 0,
        resource_pressure_routers: 1,
        active_sessions: activeSessions,
        suspected_stale_sessions: 2,
        suspected_stale_session_threshold_seconds: 900,
        open_accounting_anomalies: 0,
        coa_summary: {
          window_hours: 24,
          window_start: "2026-11-27T12:00:00Z",
          window_end: "2026-11-28T12:00:00Z",
          total_attempts: 20,
          acked: 19,
          naked: 1,
          timed_out: 0,
          network_blocked: 0,
          error: 0,
          ack_rate_pct: 95,
          avg_latency_ms: 42,
        },
        sites: [
          {
            site_id: "site-1",
            site_name: "Westlands Core",
            site_code: "NBO-WEST",
            site_status: "ACTIVE",
            total_routers: 10,
            online: 9,
            degraded: 1,
            offline: 0,
            registered: 0,
            maintenance: 0,
            stale_health_checks: 0,
          },
        ],
      },
    },
    reconciliation: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: {
        tenant_id: "t-1",
        evaluated_at: "2026-11-28T12:00:00Z",
        total_findings: 3,
        open_findings: 1,
        acknowledged_findings: 0,
        resolved_findings: 2,
        dismissed_findings: 0,
        open_by_classification: { DETERMINISTIC: 1 },
        open_by_severity: { HIGH: 1 },
        open_by_rule_code: { PAYMENT_UNALLOCATED: 1 },
        latest_run: null,
      },
    },
    jobs: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: {
        tenant_id: "t-1",
        evaluated_at: "2026-11-28T12:00:00Z",
        total_jobs: 50,
        pending: 2,
        running: 1,
        partial_retry: 0,
        succeeded: 46,
        failed: 1,
        dead_letter: 0,
        stuck_running: 0,
        total_attempts: 55,
        by_job_type: { ACTIVATE: 50 },
      },
    },
    recovery: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: {
        tenant_id: "t-1",
        total_operations: 4,
        by_status: { COMPLETED: 4 },
        by_action_type: { RETRY_PROVISIONING_JOB: 4 },
        circuit_breaker_open: false,
      },
    },
    unhealthyRouters: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: {
        tenant_id: "t-1",
        evaluated_at: "2026-11-28T12:00:00Z",
        total: 1,
        limit: 5,
        offset: 0,
        items: [
          {
            router_id: "r-1",
            name: "Kilimani-Edge-01",
            vendor: "MIKROTIK",
            site_id: "site-1",
            site_name: "Westlands Core",
            nas_identifier: "nas-kilimani-01",
            status: "DEGRADED",
            is_unhealthy: true,
            health_check_stale: false,
            last_seen_at: "2026-11-28T11:59:00Z",
            last_health_check_at: "2026-11-28T11:59:00Z",
            last_health_error: null,
            latest_latency_ms: 85,
            latest_cpu_load_pct: 91,
            latest_memory_used_pct: 64,
            latest_uptime_seconds: 86400,
            cpu_pressure: true,
            memory_pressure: false,
            latency_pressure: false,
            active_sessions: 38,
            suspected_stale_sessions: 0,
            open_accounting_anomalies: 0,
            coa_attempts_in_window: 5,
            coa_failures_in_window: 0,
          },
        ],
      },
    },
    openFindings: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: [
        {
          id: "f-1",
          tenant_id: "t-1",
          dedup_key: "pay:1",
          rule_code: "PAYMENT_UNALLOCATED",
          classification: "DETERMINISTIC",
          severity: "HIGH",
          resource_type: "payment",
          resource_id: "p-1",
          summary: "M-Pesa payment settled without subscription allocation",
          evidence_json: {},
          expected_value: "1500.00",
          actual_value: "0.00",
          currency_code: "KES",
          resolution_status: "OPEN",
          resolution_notes: null,
          resolved_by_user_id: null,
          resolved_at: null,
          first_detected_at: "2026-11-28T10:00:00Z",
          last_detected_at: "2026-11-28T12:00:00Z",
          last_run_id: null,
          occurrence_count: 1,
        },
      ],
    },
    activeIncidents: {
      ok: true,
      status: 200,
      error: null,
      errorCode: null,
      data: [
        {
          id: "inc-1",
          scope: "TENANT",
          tenant_id: "t-1",
          dedup_key: "router_offline:r-1",
          source_subsystem: "NETWORK_MONITORING",
          category: "ROUTER_OFFLINE",
          resource_type: "router",
          resource_id: "r-1",
          severity: "HIGH",
          status: "OPEN",
          title: "Kilimani-Edge-01 unreachable on health poll",
          summary: "Router failed 3 consecutive synthetic health checks",
          evidence_json: {},
          occurrence_count: 3,
          first_detected_at: "2026-11-28T11:50:00Z",
          last_seen_at: "2026-11-28T12:00:00Z",
          clear_observation_count: 0,
          last_clear_observed_at: null,
          ack_sla_due_at: null,
          resolve_sla_due_at: null,
          escalation_level: 0,
          acknowledged_at: null,
          acknowledged_by_user_id: null,
          assigned_to_user_id: null,
          resolved_at: null,
          resolved_by_user_id: null,
          resolution_notes: null,
          closed_at: null,
          closed_by_user_id: null,
          suppressed_until: null,
          parent_incident_id: null,
          created_at: "2026-11-28T11:50:00Z",
          updated_at: "2026-11-28T12:00:00Z",
        },
      ],
    },
  };
}

describe("Executive Dashboard (M12.3)", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("renders live executive KPIs, distribution charts, unhealthy routers, and open findings", async () => {
    const auth = makeAuth();
    mockUseAuth.mockReturnValue({
      auth,
      workspace: makeWorkspace(),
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
    mockFetchDashboard.mockResolvedValueOnce(makeHealthySnapshot(142));

    render(<DashboardOverviewPage />);

    await waitFor(() => {
      expect(screen.getByText("142")).toBeInTheDocument();
    });
    expect(screen.getByText("90%")).toBeInTheDocument();
    expect(screen.getByText("Kilimani-Edge-01")).toBeInTheDocument();
    expect(
      screen.getByText("M-Pesa payment settled without subscription allocation")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Kilimani-Edge-01 unreachable on health poll")
    ).toBeInTheDocument();
    expect(screen.getByText("Router Fleet Distribution")).toBeInTheDocument();
    expect(screen.getByText("Open Findings by Severity")).toBeInTheDocument();
  });

  it("handles partial API failure gracefully and allows retry recovery", async () => {
    const user = userEvent.setup();
    const auth = makeAuth();
    mockUseAuth.mockReturnValue({
      auth,
      workspace: makeWorkspace(),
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

    const partial = makeHealthySnapshot(88);
    mockFetchDashboard
      .mockResolvedValueOnce({
        ...partial,
        reconciliation: {
          ok: false,
          status: 503,
          data: null,
          error: "Reconciliation unavailable",
          errorCode: "API_ERROR",
        },
      })
      .mockResolvedValueOnce(makeHealthySnapshot(99));

    render(<DashboardOverviewPage />);

    await waitFor(() => {
      expect(screen.getByText("88")).toBeInTheDocument();
    });
    expect(screen.getByText(/Reconciliation unavailable/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => {
      expect(screen.getByText("99")).toBeInTheDocument();
    });
  });

  it("does not call ops APIs when user lacks ops.read permission", async () => {
    const auth = makeAuth({ permissions: ["tenants.read"] });
    mockUseAuth.mockReturnValue({
      auth,
      workspace: makeWorkspace(),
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

    render(<DashboardOverviewPage />);

    expect(screen.getByText("Operational telemetry restricted")).toBeInTheDocument();
    expect(mockFetchDashboard).not.toHaveBeenCalled();
  });

  it("resets dashboard child state and fetches fresh data when active_tenant_id changes", async () => {
    const auth1 = makeAuth({ active_tenant_id: "t-1" });
    const auth2 = makeAuth({ active_tenant_id: "t-2" });

    mockUseAuth.mockReturnValue({
      auth: auth1,
      workspace: makeWorkspace("t-1", "Savannah Fiber"),
      loading: false,
      switchingTenant: false,
      error: null,
      hasPermission: (p: string) => auth1.permissions.includes(p),
      hasAnyPermission: (ps: string[]) => ps.some((p) => auth1.permissions.includes(p)),
      switchTenant: vi.fn(),
      refreshAuth: vi.fn(),
      refreshWorkspace: vi.fn(),
      logout: vi.fn(),
    });
    mockFetchDashboard
      .mockResolvedValueOnce(makeHealthySnapshot(111))
      .mockResolvedValueOnce(makeHealthySnapshot(222));

    const { rerender } = render(
      <DashboardShell>
        <DashboardOverviewPage />
      </DashboardShell>
    );

    await waitFor(() => {
      expect(screen.getByText("111")).toBeInTheDocument();
    });

    // Simulate tenant switch to t-2: DashboardShell keys children by active_tenant_id.
    mockUseAuth.mockReturnValue({
      auth: auth2,
      workspace: makeWorkspace("t-2", "Rift Broadband"),
      loading: false,
      switchingTenant: false,
      error: null,
      hasPermission: (p: string) => auth2.permissions.includes(p),
      hasAnyPermission: (ps: string[]) => ps.some((p) => auth2.permissions.includes(p)),
      switchTenant: vi.fn(),
      refreshAuth: vi.fn(),
      refreshWorkspace: vi.fn(),
      logout: vi.fn(),
    });

    rerender(
      <DashboardShell>
        <DashboardOverviewPage />
      </DashboardShell>
    );

    await waitFor(() => {
      expect(screen.getByText("222")).toBeInTheDocument();
    });
    expect(screen.queryByText("111")).not.toBeInTheDocument();
    expect(mockFetchDashboard).toHaveBeenCalledTimes(2);
  });

  it("renders empty open incidents state and marks Incidents & NOC Alerts as Live on ReportsPage (M12.12-B)", async () => {
    const auth = makeAuth();
    mockUseAuth.mockReturnValue({
      auth,
      workspace: makeWorkspace(),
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

    const healthy = makeHealthySnapshot(50);
    mockFetchDashboard.mockResolvedValueOnce({
      ...healthy,
      activeIncidents: {
        ok: true,
        status: 200,
        data: [],
        error: null,
        errorCode: null,
      },
    });

    const { unmount } = render(<DashboardOverviewPage />);
    await waitFor(() => {
      expect(screen.getByText("No open incidents")).toBeInTheDocument();
    });
    unmount();

    render(<ReportsPage />);
    expect(screen.getByText("Active Operational Incidents & NOC Alerts")).toBeInTheDocument();
    expect(screen.getByText(/GET \/api\/v1\/ops\/incidents/i)).toBeInTheDocument();
    expect(screen.getAllByText(/GET \/api\/v1\/analytics\/overview/i).length).toBe(2);
    expect(screen.queryByText("Needs Backend Aggregation")).not.toBeInTheDocument();
    expect(screen.getAllByText("Live").length).toBe(7);
  });

  it("ignores a stale executive snapshot response after a tenant switch", async () => {
    const auth1 = makeAuth({ active_tenant_id: "t-1" });
    const auth2 = makeAuth({ active_tenant_id: "t-2" });
    const makeCtx = (a: AuthState, id: string, name: string) => ({
      auth: a,
      workspace: makeWorkspace(id, name),
      loading: false,
      switchingTenant: false,
      error: null,
      hasPermission: (p: string) => a.permissions.includes(p),
      hasAnyPermission: (ps: string[]) => ps.some((p) => a.permissions.includes(p)),
      switchTenant: vi.fn(),
      refreshAuth: vi.fn(),
      refreshWorkspace: vi.fn(),
      logout: vi.fn(),
    });

    let resolveReq1!: (val: ReturnType<typeof makeHealthySnapshot>) => void;
    let resolveReq2!: (val: ReturnType<typeof makeHealthySnapshot>) => void;
    let resolveReq3!: (val: ReturnType<typeof makeHealthySnapshot>) => void;
    const req1 = new Promise<ReturnType<typeof makeHealthySnapshot>>((r) => {
      resolveReq1 = r;
    });
    const req2 = new Promise<ReturnType<typeof makeHealthySnapshot>>((r) => {
      resolveReq2 = r;
    });
    const req3 = new Promise<ReturnType<typeof makeHealthySnapshot>>((r) => {
      resolveReq3 = r;
    });

    mockFetchDashboard
      .mockReturnValueOnce(req1)
      .mockReturnValueOnce(req2)
      .mockReturnValueOnce(req3);

    // Mount on t-1 (req1), switch to t-2 (req2), switch back to t-1 (req3).
    // Even though req1 belongs to t-1, it is superseded and must be ignored.
    mockUseAuth.mockReturnValue(makeCtx(auth1, "t-1", "Savannah Fiber"));
    const { rerender } = render(<DashboardOverviewPage />);

    mockUseAuth.mockReturnValue(makeCtx(auth2, "t-2", "Rift Broadband"));
    rerender(<DashboardOverviewPage />);

    mockUseAuth.mockReturnValue(makeCtx(auth1, "t-1", "Savannah Fiber"));
    rerender(<DashboardOverviewPage />);

    resolveReq3(makeHealthySnapshot(333));
    await waitFor(() => {
      expect(screen.getByText("333")).toBeInTheDocument();
    });

    // Late resolution of req1 (stale t-1) and req2 (stale t-2) must not overwrite 333.
    resolveReq1(makeHealthySnapshot(111));
    resolveReq2(makeHealthySnapshot(222));
    await waitFor(() => {
      expect(screen.getByText("333")).toBeInTheDocument();
    });
    expect(screen.queryByText("111")).not.toBeInTheDocument();
    expect(screen.queryByText("222")).not.toBeInTheDocument();
    expect(mockFetchDashboard).toHaveBeenCalledTimes(3);
  });
});
