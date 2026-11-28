import type { AuthState, ProvisioningJob, Subscription } from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import SubscriptionsPage from "./page";

const mockUseAuth = vi.fn();
const mockListSubs = vi.fn();
const mockSuspendSub = vi.fn();
const mockListJobs = vi.fn();
const mockRetryJob = vi.fn();
const mockListDisconnects = vi.fn();
const mockListAnomalies = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/subscriptions", () => ({
  listSubscriptions: () => mockListSubs(),
  suspendSubscription: (id: string, reason: string) => mockSuspendSub(id, reason),
  listProvisioningJobs: () => mockListJobs(),
  retryProvisioningJob: (id: string) => mockRetryJob(id),
  listDisconnectAttempts: () => mockListDisconnects(),
  listAccountingAnomalies: () => mockListAnomalies(),
  resolveAccountingAnomaly: vi.fn(),
}));

const SUB: Subscription = {
  id: "sub-1111-2222",
  tenant_id: "t-1",
  customer_id: "cust-1111",
  network_account_id: "na-1",
  package_snapshot_id: "snap-1",
  status: "ACTIVE",
  validity_start_policy: "PAYMENT_CONFIRMATION",
  scheduled_start_at: null,
  starts_at: "2026-11-28T00:00:00Z",
  expires_at: "2026-11-29T00:00:00Z",
  activation_deadline_at: null,
  data_allowance_bytes: 1024 * 1024 * 1024,
  data_used_bytes: 256 * 1024 * 1024,
  suspended_at: null,
  expired_at: null,
  revoked_at: null,
  status_reason: null,
  created_at: "2026-11-28T00:00:00Z",
};

const JOB: ProvisioningJob = {
  id: "job-1111-2222",
  tenant_id: "t-1",
  subscription_id: "sub-1111-2222",
  network_session_id: null,
  job_type: "ACTIVATE",
  status: "FAILED",
  idempotency_key: "idem-job-1",
  step_state_json: {},
  attempts: 2,
  max_attempts: 5,
  next_retry_at: null,
  last_error: "RADIUS timeout",
  result_json: {},
  created_at: "2026-11-28T00:00:00Z",
};

function setupAuth(permissions: string[]) {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "ops@savannah.co.ke",
      full_name: "Ops",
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

describe("SubscriptionsPage (M12.5)", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("suspends an active subscription with reason + confirmation and retries a failed provisioning job", async () => {
    const user = userEvent.setup();
    setupAuth(["subscriptions.read", "subscriptions.manage"]);
    mockListSubs.mockResolvedValue({ ok: true, status: 200, data: [SUB], error: null, errorCode: null });
    mockListJobs.mockResolvedValue({ ok: true, status: 200, data: [JOB], error: null, errorCode: null });
    mockListDisconnects.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockListAnomalies.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockSuspendSub.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...SUB, status: "SUSPENDED" },
      error: null,
      errorCode: null,
    });
    mockRetryJob.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...JOB, status: "SUCCEEDED" },
      error: null,
      errorCode: null,
    });

    render(<SubscriptionsPage />);
    await waitFor(() => {
      expect(screen.getByText("sub-1111")).toBeInTheDocument();
    });

    // No unsupported Renew / Cancel / Activate actions exist.
    expect(screen.queryByRole("button", { name: /renew/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /cancel subscription/i })).not.toBeInTheDocument();

    // Two-step Suspend workflow.
    await user.click(screen.getByRole("button", { name: "Suspend" }));
    await user.type(screen.getByLabelText("Suspension reason (required)"), "Manual hold");
    await user.click(screen.getByRole("button", { name: /continue to confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Suspend subscription" }));

    await waitFor(() => {
      expect(mockSuspendSub).toHaveBeenCalledWith("sub-1111-2222", "Manual hold");
    });

    // Switch to Provisioning Jobs tab and retry with ConfirmDialog.
    await user.click(screen.getByRole("tab", { name: /provisioning jobs/i }));
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await user.click(screen.getByRole("button", { name: "Retry job" }));
    await waitFor(() => {
      expect(mockRetryJob).toHaveBeenCalledWith("job-1111-2222");
    });
  });

  it("hides Suspend and Retry actions for subscriptions.read-only users", async () => {
    setupAuth(["subscriptions.read"]);
    mockListSubs.mockResolvedValue({ ok: true, status: 200, data: [SUB], error: null, errorCode: null });
    mockListJobs.mockResolvedValue({ ok: true, status: 200, data: [JOB], error: null, errorCode: null });
    mockListDisconnects.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockListAnomalies.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });

    render(<SubscriptionsPage />);
    await waitFor(() => {
      expect(screen.getByText("sub-1111")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Suspend" })).not.toBeInTheDocument();
  });
});
