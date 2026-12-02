import type {
  AuthState,
  BandwidthProfile,
  InternetPackage,
  NetworkAccount,
  NetworkSession,
  PackageSnapshot,
  Subscription,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RadiusAccountSyncModal } from "./customers/RadiusAccountSyncModal";
import { PackageCardGrid } from "./packages/PackageCardGrid";
import {
  EditPackageModal,
  SnapshotInspectorModal,
} from "./packages/PackageEditSnapshotModals";
import SubscriptionsPage from "./subscriptions/page";

const mockUseAuth = vi.fn();
const mockSyncRadiusAccount = vi.fn();
const mockUpdateInternetPackage = vi.fn();
const mockListSubscriptions = vi.fn();
const mockListJobs = vi.fn();
const mockListDisconnects = vi.fn();
const mockListAnomalies = vi.fn();
const mockProcessOutbox = vi.fn();
const mockSweepDue = vi.fn();
const mockListSessions = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/customers", () => ({
  syncRadiusAccount: (id: string, payload: unknown) =>
    mockSyncRadiusAccount(id, payload),
}));

vi.mock("@/lib/api/packages", () => ({
  updateInternetPackage: (id: string, payload: unknown) =>
    mockUpdateInternetPackage(id, payload),
}));

vi.mock("@/lib/api/network", () => ({
  listNetworkSessions: (limit: number) => mockListSessions(limit),
}));

vi.mock("@/lib/api/subscriptions", () => ({
  listSubscriptions: () => mockListSubscriptions(),
  listProvisioningJobs: () => mockListJobs(),
  listDisconnectAttempts: () => mockListDisconnects(),
  listAccountingAnomalies: () => mockListAnomalies(),
  suspendSubscription: vi.fn(),
  retryProvisioningJob: vi.fn(),
  resolveAccountingAnomaly: vi.fn(),
  processSubscriptionOutbox: () => mockProcessOutbox(),
  sweepDueSubscriptions: () => mockSweepDue(),
}));

const SAMPLE_ACCOUNT: NetworkAccount = {
  id: "acc-1",
  tenant_id: "t-1",
  customer_id: "cust-1",
  site_id: null,
  account_type: "PPPOE",
  username: "amina.home",
  status: "ACTIVE",
  created_at: "2026-11-28T00:00:00Z",
};

const SAMPLE_PROFILE: BandwidthProfile = {
  id: "bp-1",
  tenant_id: "t-1",
  name: "20M Fiber",
  code: "FIBER_20M",
  download_kbps: 20000,
  upload_kbps: 10000,
  burst_download_kbps: 25000,
  burst_upload_kbps: 12000,
  priority: 8,
  status: "ACTIVE",
  created_at: "2026-11-28T00:00:00Z",
};

const SAMPLE_PACKAGE: InternetPackage = {
  id: "pkg-1",
  tenant_id: "t-1",
  bandwidth_profile_id: "bp-1",
  name: "Home 20 Mbps Monthly",
  code: "HOME_20M",
  description: "Reliable home fiber",
  package_type: "RECURRING",
  price: "2999.00",
  currency_code: "KES",
  validity_minutes: 43200,
  validity_start_policy: "PAYMENT_CONFIRMATION",
  data_allowance_mb: null,
  is_unlimited: true,
  fair_usage_policy: "Standard FUP",
  concurrent_session_limit: 4,
  renewal_policy: "MANUAL",
  version: 2,
  status: "ACTIVE",
  created_at: "2026-11-28T00:00:00Z",
  updated_at: "2026-11-28T00:00:00Z",
};

const SAMPLE_SNAPSHOT: PackageSnapshot = {
  id: "snap-1234567890",
  tenant_id: "t-1",
  internet_package_id: "pkg-1",
  package_version: 2,
  package_name: "Home 20 Mbps Monthly",
  package_code: "HOME_20M",
  package_type: "RECURRING",
  price: "2999.00",
  currency_code: "KES",
  validity_minutes: 43200,
  validity_start_policy: "PAYMENT_CONFIRMATION",
  data_allowance_mb: null,
  is_unlimited: true,
  fair_usage_policy: "Standard FUP",
  concurrent_session_limit: 4,
  renewal_policy: "MANUAL",
  bandwidth_profile_id: "bp-1",
  bandwidth_profile_code: "FIBER_20M",
  download_kbps: 20000,
  upload_kbps: 10000,
  burst_download_kbps: 25000,
  burst_upload_kbps: 12000,
  snapshot_json: {},
  created_at: "2026-12-01T10:00:00Z",
};

function setupSubAuth(permissions: string[]) {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "ops@savannah.co.ke",
      full_name: "Ops User",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "s-1",
    active_tenant_id: "t-1",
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

describe("M14.5 Customers, Packages & Subscriptions Workflows", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("wipes write-only RADIUS password and requires confirmation in RadiusAccountSyncModal", async () => {
    const user = userEvent.setup();
    const onSynced = vi.fn();
    const onClose = vi.fn();
    mockSyncRadiusAccount.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        network_account_id: "acc-1",
        username: "amina.home",
        authorized: true,
        rate_limit: "20M/10M",
        check_attributes_count: 2,
        reply_attributes_count: 1,
      },
      error: null,
    });

    render(
      <RadiusAccountSyncModal
        account={SAMPLE_ACCOUNT}
        onClose={onClose}
        onSynced={onSynced}
      />
    );

    const pwdInput = screen.getByLabelText(/Network Password/i);
    await user.type(pwdInput, "secret12345");
    await user.click(screen.getByRole("button", { name: /Sync to RADIUS/i }));

    // Confirmation dialog required before API call
    expect(mockSyncRadiusAccount).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Sync Account" }));

    await waitFor(() => {
      expect(mockSyncRadiusAccount).toHaveBeenCalledWith("acc-1", {
        network_password: "secret12345",
        simultaneous_use: 1,
        framed_ip_address: null,
      });
    });
    expect(pwdInput).toHaveValue("");
    expect(onSynced).toHaveBeenCalledTimes(1);
  });

  it("renders PackageCardGrid with burst/validity/max-devices and respects canManage permission", async () => {
    const user = userEvent.setup();
    const onEdit = vi.fn();
    const onSnapshot = vi.fn();
    const profileMap = new Map([[SAMPLE_PROFILE.id, SAMPLE_PROFILE]]);

    const { rerender } = render(
      <PackageCardGrid
        packages={[SAMPLE_PACKAGE]}
        profileById={profileMap}
        loading={false}
        canManage={false}
        onEdit={onEdit}
        onCreateSnapshot={onSnapshot}
        onToggleStatus={vi.fn()}
      />
    );

    expect(screen.getByText("Home 20 Mbps Monthly")).toBeInTheDocument();
    expect(screen.getByText("20 Mbps")).toBeInTheDocument();
    expect(screen.getByText("25 Mbps / 12 Mbps")).toBeInTheDocument();
    expect(screen.getByText("KES 2999.00")).toBeInTheDocument();
    expect(screen.getByText("Unlimited (FUP)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit/i })).not.toBeInTheDocument();

    rerender(
      <PackageCardGrid
        packages={[SAMPLE_PACKAGE]}
        profileById={profileMap}
        loading={false}
        canManage
        onEdit={onEdit}
        onCreateSnapshot={onSnapshot}
        onToggleStatus={vi.fn()}
      />
    );

    await user.click(screen.getByRole("button", { name: /Edit/i }));
    expect(onEdit).toHaveBeenCalledWith(SAMPLE_PACKAGE);
    await user.click(screen.getByRole("button", { name: /Snapshot/i }));
    expect(onSnapshot).toHaveBeenCalledWith(SAMPLE_PACKAGE);
  });

  it("submits supported fields in EditPackageModal and renders SnapshotInspectorModal", async () => {
    const user = userEvent.setup();
    const onUpdated = vi.fn();
    mockUpdateInternetPackage.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...SAMPLE_PACKAGE, name: "Home 20 Mbps Pro", version: 3 },
      error: null,
    });

    render(
      <>
        <EditPackageModal
          pkg={SAMPLE_PACKAGE}
          profiles={[SAMPLE_PROFILE]}
          onClose={vi.fn()}
          onUpdated={onUpdated}
        />
        <SnapshotInspectorModal snapshot={SAMPLE_SNAPSHOT} onClose={vi.fn()} />
      </>
    );

    const nameInput = screen.getByLabelText(/Package Name/i);
    await user.clear(nameInput);
    await user.type(nameInput, "Home 20 Mbps Pro");
    await user.click(screen.getByRole("button", { name: "Save Package" }));

    await waitFor(() => {
      expect(mockUpdateInternetPackage).toHaveBeenCalledTimes(1);
    });
    expect(onUpdated).toHaveBeenCalledWith(
      expect.objectContaining({ name: "Home 20 Mbps Pro", version: 3 })
    );
    expect(screen.getByText("snap-1234567890")).toBeInTheDocument();
  });

  it("paginates subscriptions, shows Online/IP when network.routers.read is held, and confirms Process Outbox & Sweep Due", async () => {
    const user = userEvent.setup();
    setupSubAuth(["subscriptions.read", "subscriptions.manage", "network.routers.read"]);

    const futureIso = new Date(Date.now() + 3 * 24 * 60 * 60 * 1000).toISOString();
    const subs: Subscription[] = Array.from({ length: 16 }).map((_, idx) => ({
      id: `sub-${String(idx + 1).padStart(4, "0")}-aaaa`,
      tenant_id: "t-1",
      customer_id: `cust-${idx + 1}`,
      network_account_id: idx === 0 ? "acc-online" : `acc-${idx + 1}`,
      package_snapshot_id: "snap-1",
      status: "ACTIVE",
      validity_start_policy: "PAYMENT_CONFIRMATION",
      scheduled_start_at: null,
      starts_at: "2026-11-28T00:00:00Z",
      expires_at: futureIso,
      activation_deadline_at: null,
      data_allowance_bytes: null,
      data_used_bytes: 0,
      suspended_at: null,
      expired_at: null,
      revoked_at: null,
      status_reason: null,
      created_at: "2026-11-28T00:00:00Z",
    }));

    const activeSession: NetworkSession = {
      id: "sess-1",
      tenant_id: "t-1",
      router_id: "r-1",
      network_account_id: "acc-online",
      acct_unique_id: "u-1",
      acct_session_id: "as-1",
      username: "amina.home",
      nas_ip_address: "10.0.0.1",
      framed_ip_address: "10.20.0.42",
      mac_address: null,
      status: "ACTIVE",
      started_at: "2026-12-01T09:00:00Z",
      last_interim_at: null,
      stopped_at: null,
      session_duration_seconds: 1200,
      input_octets: 0,
      output_octets: 0,
      termination_cause: null,
    };

    mockListSubscriptions.mockResolvedValue({ ok: true, status: 200, data: subs, error: null });
    mockListJobs.mockResolvedValue({ ok: true, status: 200, data: [], error: null });
    mockListDisconnects.mockResolvedValue({ ok: true, status: 200, data: [], error: null });
    mockListAnomalies.mockResolvedValue({ ok: true, status: 200, data: [], error: null });
    mockListSessions.mockResolvedValue({
      ok: true,
      status: 200,
      data: [activeSession],
      error: null,
    });
    mockProcessOutbox.mockResolvedValue({
      ok: true,
      status: 200,
      data: { processed: 2 },
      error: null,
    });
    mockSweepDue.mockResolvedValue({
      ok: true,
      status: 200,
      data: { expired: 1 },
      error: null,
    });

    render(<SubscriptionsPage />);

    await waitFor(() => {
      expect(screen.getByText("10.20.0.42")).toBeInTheDocument();
    });
    expect(screen.getByText("Online")).toBeInTheDocument();
    expect(screen.getAllByText(/d left/i).length).toBeGreaterThan(0);

    // Pagination: 16 items -> Page 1 of 2
    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(screen.getByText(/sub-0016/i)).toBeInTheDocument();

    // Process Outbox requires confirmation
    await user.click(screen.getByRole("button", { name: "Process Outbox" }));
    expect(mockProcessOutbox).not.toHaveBeenCalled();
    const outboxConfirmBtns = screen.getAllByRole("button", { name: "Process Outbox" });
    await user.click(outboxConfirmBtns[outboxConfirmBtns.length - 1]);
    await waitFor(() => {
      expect(mockProcessOutbox).toHaveBeenCalledTimes(1);
    });

    // Sweep Due requires confirmation
    await user.click(screen.getByRole("button", { name: "Sweep Due" }));
    expect(mockSweepDue).not.toHaveBeenCalled();
    const sweepConfirmBtns = screen.getAllByRole("button", { name: "Sweep Due" });
    await user.click(sweepConfirmBtns[sweepConfirmBtns.length - 1]);
    await waitFor(() => {
      expect(mockSweepDue).toHaveBeenCalledTimes(1);
    });
  }, 15_000);

  it("does not call listNetworkSessions when network.routers.read is absent on SubscriptionsPage", async () => {
    setupSubAuth(["subscriptions.read"]);
    mockListSubscriptions.mockResolvedValue({ ok: true, status: 200, data: [], error: null });
    mockListJobs.mockResolvedValue({ ok: true, status: 200, data: [], error: null });
    mockListDisconnects.mockResolvedValue({ ok: true, status: 200, data: [], error: null });
    mockListAnomalies.mockResolvedValue({ ok: true, status: 200, data: [], error: null });

    render(<SubscriptionsPage />);

    await waitFor(() => {
      expect(mockListSubscriptions).toHaveBeenCalledTimes(1);
    });
    expect(mockListSessions).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Process Outbox" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sweep Due" })).not.toBeInTheDocument();
  });
});
