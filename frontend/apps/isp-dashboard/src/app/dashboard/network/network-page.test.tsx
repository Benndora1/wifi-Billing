import type {
  AuthState,
  MonitoredRoutersPage,
  NetworkFleetSummary,
  NetworkSession,
  RouterDiagnostics,
  RouterPollSweepResult,
  RouterRecord,
  UsageAggregate,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { DashboardShell } from "@/components/layout/dashboard-shell";

import NetworkPage from "./page";

const mockUseAuth = vi.fn();
const mockGetFleetSummary = vi.fn();
const mockListMonitored = vi.fn();
const mockListRouters = vi.fn();
const mockRegisterRouter = vi.fn();
const mockRotateCred = vi.fn();
const mockRunHealthCheck = vi.fn();
const mockGetDiagnostics = vi.fn();
const mockGetRadiusSummary = vi.fn();
const mockPollRouters = vi.fn();
const mockSyncNas = vi.fn();
const mockListSites = vi.fn();
const mockListSessions = vi.fn();
const mockListUsage = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/network",
}));

vi.mock("@/lib/api/network", () => ({
  getNetworkFleetSummary: () => mockGetFleetSummary(),
  listMonitoredRouters: (p: unknown) => mockListMonitored(p),
  listRouters: () => mockListRouters(),
  registerRouter: (p: unknown) => mockRegisterRouter(p),
  rotateRouterCredential: (id: string, p: unknown) => mockRotateCred(id, p),
  runRouterHealthCheck: (id: string) => mockRunHealthCheck(id),
  listRouterHealthMetrics: vi.fn().mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null }),
  getRouterDiagnostics: (id: string) => mockGetDiagnostics(id),
  getRadiusOperationalSummary: () => mockGetRadiusSummary(),
  pollTenantRouters: (p: unknown) => mockPollRouters(p),
  syncRouterNas: (id: string) => mockSyncNas(id),
  listNetworkSites: () => mockListSites(),
  createNetworkSite: vi.fn(),
  listNetworkSessions: (lim: number) => mockListSessions(lim),
  listUsageAggregates: (lim: number) => mockListUsage(lim),
}));

const FLEET_SUMMARY: NetworkFleetSummary = {
  tenant_id: "t-1",
  evaluated_at: "2026-11-28T12:00:00Z",
  overall_status: "HEALTHY",
  total_routers: 2,
  online_routers: 2,
  degraded_routers: 0,
  offline_routers: 0,
  registered_routers: 0,
  maintenance_routers: 0,
  stale_health_check_routers: 0,
  resource_pressure_routers: 0,
  active_sessions: 12,
  suspected_stale_sessions: 0,
  suspected_stale_session_threshold_seconds: 900,
  open_accounting_anomalies: 0,
  coa_summary: {
    window_hours: 24,
    window_start: "2026-11-27T12:00:00Z",
    window_end: "2026-11-28T12:00:00Z",
    total_attempts: 4,
    acked: 4,
    naked: 0,
    timed_out: 0,
    network_blocked: 0,
    error: 0,
    ack_rate_pct: 100,
    avg_latency_ms: 25,
  },
  sites: [],
};

const MONITORED_PAGE: MonitoredRoutersPage = {
  tenant_id: "t-1",
  evaluated_at: "2026-11-28T12:00:00Z",
  total: 1,
  limit: 20,
  offset: 0,
  items: [
    {
      router_id: "r-1",
      name: "Westlands-CCR",
      vendor: "MIKROTIK",
      site_id: null,
      site_name: "Westlands",
      nas_identifier: "nas-west-01",
      status: "ONLINE",
      is_unhealthy: false,
      health_check_stale: false,
      last_seen_at: "2026-11-28T12:00:00Z",
      last_health_check_at: "2026-11-28T12:00:00Z",
      last_health_error: null,
      latest_latency_ms: 14,
      latest_cpu_load_pct: 22,
      latest_memory_used_pct: 41,
      latest_uptime_seconds: 100000,
      cpu_pressure: false,
      memory_pressure: false,
      latency_pressure: false,
      active_sessions: 12,
      suspected_stale_sessions: 0,
      open_accounting_anomalies: 0,
      coa_attempts_in_window: 1,
      coa_failures_in_window: 0,
    },
  ],
};

const DIAGNOSTICS: RouterDiagnostics = {
  tenant_id: "t-1",
  evaluated_at: "2026-11-28T12:00:00Z",
  router_id: "r-1",
  name: "Westlands-CCR",
  vendor: "MIKROTIK",
  model: "CCR2004",
  routeros_version: "7.14",
  site_id: null,
  site_name: "Westlands",
  nas_identifier: "nas-west-01",
  nas_ip_address: "10.0.0.1",
  status: "ONLINE",
  health_check_stale: false,
  last_seen_at: "2026-11-28T12:00:00Z",
  last_health_check_at: "2026-11-28T12:00:00Z",
  last_health_error: null,
  consecutive_failures: 0,
  cpu_pressure: false,
  memory_pressure: false,
  latency_pressure: false,
  avg_latency_ms: 14,
  max_latency_ms: 20,
  reboot_detected: false,
  reboot_detected_at: null,
  previous_uptime_seconds: null,
  current_uptime_seconds: 100000,
  active_sessions: 12,
  suspected_stale_sessions: 0,
  suspected_stale_session_threshold_seconds: 900,
  open_accounting_anomalies: 0,
  accounting_receipts_in_window: 10,
  coa_summary: FLEET_SUMMARY.coa_summary,
  credential_readiness: {
    has_api_credential: true,
    api_key_version: 1,
    has_radius_nas_secret: true,
    radius_secret_key_version: 1,
    has_radius_coa_secret: true,
    coa_secret_key_version: 1,
    nas_synchronized: true,
    nas_sync_issue: null,
  },
  recent_metrics: [],
};

const POLL_RESULT: RouterPollSweepResult = {
  tenant_id: "t-1",
  started_at: "2026-11-28T12:00:00Z",
  finished_at: "2026-11-28T12:00:02Z",
  batch_size: 20,
  max_routers: 100,
  max_concurrency: 4,
  total_eligible: 3,
  polled: 2,
  online: 1,
  degraded: 0,
  offline: 0,
  skipped_in_progress: 1,
  skipped_lock_unavailable: 0,
  errors: 1,
  truncated_by_limit: false,
  results: [],
};

const SESSION: NetworkSession = {
  id: "ns-1",
  tenant_id: "t-1",
  router_id: "r-1",
  network_account_id: "na-1",
  acct_unique_id: "u-1",
  acct_session_id: "s-1",
  username: "amina.home",
  nas_ip_address: "10.0.0.1",
  framed_ip_address: "100.64.0.10",
  mac_address: "AA:BB:CC:DD:EE:FF",
  status: "ACTIVE",
  started_at: "2026-11-28T11:00:00Z",
  last_interim_at: "2026-11-28T11:55:00Z",
  stopped_at: null,
  session_duration_seconds: 3600,
  input_octets: 5000000,
  output_octets: 25000000,
  termination_cause: null,
};

const USAGE: UsageAggregate = {
  id: "ua-1",
  tenant_id: "t-1",
  network_account_id: "na-1",
  period_date: "2026-11-28",
  total_input_octets: 10000000,
  total_output_octets: 50000000,
  total_session_seconds: 7200,
  session_count: 2,
};

function setupAuth(permissions: string[], tenantId = "t-1") {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "net@isp.co.ke",
      full_name: "NetOps",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "s-1",
    active_tenant_id: tenantId,
    active_membership_id: "m-1",
    permissions,
    memberships: [],
  };
  mockUseAuth.mockReturnValue({
    auth,
    workspace: null,
    loading: false,
    switchingTenant: false,
    error: null,
    hasPermission: (p: string) => permissions.includes(p),
    hasAnyPermission: (ps: string[]) => ps.some((p) => permissions.includes(p)),
    switchTenant: vi.fn(),
    refreshAuth: vi.fn(),
    refreshWorkspace: vi.fn(),
    logout: vi.fn(),
  });
}

function mockOkDefaults() {
  mockGetFleetSummary.mockResolvedValue({ ok: true, status: 200, data: FLEET_SUMMARY, error: null, errorCode: null });
  mockListMonitored.mockResolvedValue({ ok: true, status: 200, data: MONITORED_PAGE, error: null, errorCode: null });
  mockListRouters.mockResolvedValue({ ok: true, status: 200, data: [] as RouterRecord[], error: null, errorCode: null });
  mockListSites.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
  mockListSessions.mockResolvedValue({ ok: true, status: 200, data: [SESSION], error: null, errorCode: null });
  mockListUsage.mockResolvedValue({ ok: true, status: 200, data: [USAGE], error: null, errorCode: null });
  mockGetRadiusSummary.mockResolvedValue({ ok: true, status: 200, data: null, error: null, errorCode: null });
  mockGetDiagnostics.mockResolvedValue({ ok: true, status: 200, data: DIAGNOSTICS, error: null, errorCode: null });
}

describe("NetworkPage (M12.6)", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("clears router secrets on failed registration, runs confirmed fleet poll, NAS sync, and credential rotation", async () => {
    const user = userEvent.setup();
    setupAuth([
      "ops.read",
      "network.routers.read",
      "network.routers.manage",
      "network.routers.check",
      "network.sites.read",
    ]);
    mockOkDefaults();
    mockRegisterRouter.mockResolvedValueOnce({
      ok: false,
      status: 400,
      data: null,
      error: "Duplicate NAS identifier",
      errorCode: "CONFLICT",
    });
    mockPollRouters.mockResolvedValueOnce({
      ok: true,
      status: 200,
      data: POLL_RESULT,
      error: null,
      errorCode: null,
    });
    mockSyncNas.mockResolvedValueOnce({
      ok: true,
      status: 200,
      data: {
        nas_id: 42,
        router_id: "r-1",
        tenant_id: "t-1",
        nasname: "10.0.0.1",
        shortname: "nas-west-01",
        description: null,
      },
      error: null,
      errorCode: null,
    });
    mockRotateCred.mockResolvedValueOnce({
      ok: true,
      status: 200,
      data: {
        id: "cred-2",
        credential_type: "RADIUS_NAS_SECRET",
        username: null,
        key_version: 2,
        is_active: true,
        rotated_at: "2026-11-28T12:05:00Z",
        created_at: "2026-11-28T12:05:00Z",
      },
      error: null,
      errorCode: null,
    });

    render(<NetworkPage />);

    await waitFor(() => {
      expect(screen.getByText("Westlands-CCR")).toBeInTheDocument();
    });
    // Zero automatic polling on load!
    expect(mockPollRouters).not.toHaveBeenCalled();

    // 1. Register Router -> failed submission STILL clears password & RADIUS secret inputs immediately!
    await user.click(screen.getByRole("button", { name: /register router/i }));
    await user.type(screen.getByLabelText("Router name"), "Edge-02");
    await user.type(screen.getByLabelText("NAS identifier"), "nas-edge-02");
    await user.type(screen.getByLabelText("Management host"), "10.0.0.2");
    await user.type(screen.getByLabelText("API username"), "admin");
    await user.type(screen.getByLabelText("API password (min 8 chars)"), "SuperSecretPass1!");
    await user.type(
      screen.getByLabelText("RADIUS shared secret (min 12 chars)"),
      "RadiusSharedSecret123!"
    );
    await user.click(screen.getByRole("button", { name: "Register router" }));

    await waitFor(() => {
      expect(screen.getByText("Duplicate NAS identifier")).toBeInTheDocument();
    });
    expect(screen.getByLabelText("API password (min 8 chars)")).toHaveValue("");
    expect(screen.getByLabelText("RADIUS shared secret (min 12 chars)")).toHaveValue("");
    expect(window.localStorage.length).toBe(0);
    await user.click(screen.getByRole("button", { name: "Close modal" }));

    // 2. Bounded Fleet Poll with ConfirmDialog -> displays skipped & errors separately.
    await user.click(screen.getByRole("button", { name: /poll fleet/i }));
    await user.click(screen.getByRole("button", { name: "Start fleet poll" }));
    await waitFor(() => {
      expect(screen.getByText("Skipped: 1")).toBeInTheDocument();
    });
    expect(screen.getByText("Errors: 1")).toBeInTheDocument();

    // 3. Inspect router -> NAS sync & Credential Rotation with confirmation + secret wipe.
    await user.click(await screen.findByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByText("NAS Synced")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Sync FreeRADIUS NAS" }));
    await user.click(screen.getByRole("button", { name: "Sync NAS" }));
    await waitFor(() => {
      expect(screen.getByText(/FreeRADIUS NAS synced: ID #42/i)).toBeInTheDocument();
    });

    await user.selectOptions(screen.getByLabelText("Credential type"), "RADIUS_NAS_SECRET");
    await user.type(
      screen.getByLabelText(/New secret/i),
      "RotatedRadiusSecret999!"
    );
    await user.click(screen.getByRole("button", { name: /continue to rotation confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Rotate credential" }));
    await waitFor(() => {
      expect(mockRotateCred).toHaveBeenCalledWith("r-1", {
        credential_type: "RADIUS_NAS_SECRET",
        username: null,
        new_secret: "RotatedRadiusSecret999!",
      });
    });
  });

  it("enforces strict separation between ops.read and network.routers.read (sessions never exposed to ops.read-only)", async () => {
    setupAuth(["ops.read"]);
    mockOkDefaults();

    render(<NetworkPage />);
    await waitFor(() => {
      expect(screen.getByText("Westlands-CCR")).toBeInTheDocument();
    });
    expect(screen.queryByRole("tab", { name: /sessions & usage/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /poll fleet/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /register router/i })).not.toBeInTheDocument();
    expect(mockListSessions).not.toHaveBeenCalled();
    expect(mockListUsage).not.toHaveBeenCalled();
  });

  it("clears prior tenant routers and refetches when active_tenant_id switches", async () => {
    setupAuth(["ops.read"], "t-1");
    mockOkDefaults();

    const { rerender } = render(
      <DashboardShell>
        <NetworkPage />
      </DashboardShell>
    );
    await waitFor(() => {
      expect(screen.getByText("Westlands-CCR")).toBeInTheDocument();
    });

    setupAuth(["ops.read"], "t-2");
    mockListMonitored.mockResolvedValueOnce({
      ok: true,
      status: 200,
      data: { ...MONITORED_PAGE, tenant_id: "t-2", items: [], total: 0 },
      error: null,
      errorCode: null,
    });

    rerender(
      <DashboardShell>
        <NetworkPage />
      </DashboardShell>
    );

    await waitFor(() => {
      expect(screen.getByText("No monitored routers")).toBeInTheDocument();
    });
    expect(screen.queryByText("Westlands-CCR")).not.toBeInTheDocument();
  });
});
