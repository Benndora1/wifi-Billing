import type {
  AuthState,
  ReconciliationFinding,
  ReconciliationRun,
  ReconciliationSummary,
  RecoveryEvent,
  RecoveryOperation,
  RecoverySummary,
  StuckJobsReport,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import OperationsPage from "./page";

const mockUseAuth = vi.fn();
const mockGetReconciliationSummary = vi.fn();
const mockGetRecoverySummary = vi.fn();
const mockListReconciliationFindings = vi.fn();
const mockListReconciliationRuns = vi.fn();
const mockTriggerReconciliationRun = vi.fn();
const mockReviewReconciliationFinding = vi.fn();
const mockListRecoveryOperations = vi.fn();
const mockListRecoveryEvents = vi.fn();
const mockTriggerRecoverySweep = vi.fn();
const mockCancelRecoveryOperation = vi.fn();
const mockApproveDeadLetterJobReplay = vi.fn();
const mockApproveFailedOutboxReplay = vi.fn();
const mockListStuckJobs = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/operations", () => ({
  getReconciliationSummary: () => mockGetReconciliationSummary(),
  getRecoverySummary: () => mockGetRecoverySummary(),
  listReconciliationFindings: (params?: unknown) => mockListReconciliationFindings(params),
  listReconciliationRuns: (params?: unknown) => mockListReconciliationRuns(params),
  triggerReconciliationRun: (payload?: unknown) => mockTriggerReconciliationRun(payload),
  reviewReconciliationFinding: (id: string, payload: unknown) =>
    mockReviewReconciliationFinding(id, payload),
  listRecoveryOperations: (params?: unknown) => mockListRecoveryOperations(params),
  listRecoveryEvents: (params?: unknown) => mockListRecoveryEvents(params),
  triggerRecoverySweep: (maxOps?: number) => mockTriggerRecoverySweep(maxOps),
  cancelRecoveryOperation: (id: string, reason: string) => mockCancelRecoveryOperation(id, reason),
  approveDeadLetterJobReplay: (id: string, payload: unknown) =>
    mockApproveDeadLetterJobReplay(id, payload),
  approveFailedOutboxReplay: (id: string, payload: unknown) =>
    mockApproveFailedOutboxReplay(id, payload),
  listStuckJobs: () => mockListStuckJobs(),
}));

const RECON_RUN: ReconciliationRun = {
  id: "run-11111111-aaaa",
  tenant_id: "t-1",
  status: "COMPLETED",
  trigger_source: "manual",
  triggered_by_user_id: "u-1",
  batch_size: 200,
  started_at: "2026-11-28T10:00:00Z",
  last_progress_at: "2026-11-28T10:00:12Z",
  finished_at: "2026-11-28T10:00:12Z",
  rules_evaluated_json: ["PAYMENT_ALLOCATION_MISMATCH"],
  rules_failed_json: [],
  records_inspected: 120,
  findings_created: 2,
  findings_updated: 0,
  findings_reopened: 0,
  error_summary: null,
};

const RECON_SUMMARY: ReconciliationSummary = {
  tenant_id: "t-1",
  evaluated_at: "2026-11-28T10:01:00Z",
  total_findings: 3,
  open_findings: 1,
  acknowledged_findings: 1,
  resolved_findings: 1,
  dismissed_findings: 0,
  open_by_severity: { CRITICAL: 1, HIGH: 0, MEDIUM: 0, LOW: 0 },
  open_by_classification: { DETERMINISTIC: 1 },
  open_by_rule_code: { PAYMENT_ALLOCATION_MISMATCH: 1 },
  latest_run: RECON_RUN,
};

const FINDING: ReconciliationFinding = {
  id: "find-11111111-bbbb",
  tenant_id: "t-1",
  dedup_key: "PAYMENT_ALLOCATION_MISMATCH:payment:pay-11111111-cccc",
  rule_code: "PAYMENT_ALLOCATION_MISMATCH",
  classification: "DETERMINISTIC",
  severity: "CRITICAL",
  resource_type: "payment",
  resource_id: "pay-11111111-cccc",
  summary: "Payment settled amount exceeds total allocations",
  evidence_json: {},
  expected_value: "1500.00",
  actual_value: "1000.00",
  currency_code: "KES",
  resolution_status: "OPEN",
  resolution_notes: null,
  resolved_by_user_id: null,
  resolved_at: null,
  first_detected_at: "2026-11-28T10:00:05Z",
  last_detected_at: "2026-11-28T10:00:05Z",
  last_run_id: RECON_RUN.id,
  occurrence_count: 1,
};

const RECOVERY_SUMMARY: RecoverySummary = {
  tenant_id: "t-1",
  total_operations: 2,
  by_status: { PENDING: 1, SUCCEEDED: 1 },
  by_action_type: { RETRY_PROVISIONING_JOB: 2 },
  circuit_breaker_open: false,
};

const RECOVERY_OP_PENDING: RecoveryOperation = {
  id: "op-11111111-dddd",
  tenant_id: "t-1",
  action_type: "RETRY_PROVISIONING_JOB",
  target_resource_type: "provisioning_job",
  target_resource_id: "job-11111111-eeee",
  status: "PENDING",
  trigger_source: "AUTOMATIC",
  execution_epoch: 1,
  attempts: 1,
  max_attempts: 3,
  next_retry_at: "2026-11-28T10:15:00Z",
  replay_generation: 0,
  parent_operation_id: null,
  requested_by_user_id: null,
  approved_by_user_id: null,
  approved_at: null,
  reason: "Automatic retry for stalled provisioning job",
  last_error: null,
  result_json: {},
  request_id: null,
  created_at: "2026-11-28T10:05:00Z",
  updated_at: "2026-11-28T10:05:00Z",
};

const RECOVERY_EVENT: RecoveryEvent = {
  id: "ev-11111111-ffff",
  tenant_id: "t-1",
  recovery_operation_id: RECOVERY_OP_PENDING.id,
  action_type: "RETRY_PROVISIONING_JOB",
  target_resource_type: "provisioning_job",
  target_resource_id: "job-11111111-eeee",
  event_type: "ENQUEUED",
  status_before: null,
  status_after: "PENDING",
  execution_epoch: 1,
  attempt_number: 1,
  replay_generation: 0,
  actor_type: "SYSTEM",
  actor_user_id: null,
  error_message: null,
  details_json: {},
  request_id: null,
  created_at: "2026-11-28T10:05:00Z",
};

const STUCK_REPORT: StuckJobsReport = {
  tenant_id: "t-1",
  evaluated_at: "2026-11-28T10:06:00Z",
  stuck_threshold_seconds: 300,
  outbox_delay_threshold_seconds: 300,
  items: [
    {
      resource_type: "provisioning_job",
      resource_id: "job-dead-1111-2222",
      status: "DEAD_LETTER",
      job_type: "PROVISION_PPPOE",
      attempts: 5,
      age_seconds: 600,
      last_error: "Router timeout after 5 retries",
      updated_at: "2026-11-28T09:55:00Z",
      reason: "Exhausted max retry attempts",
    },
  ],
};

function makeAuth(permissions: string[]) {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "ops@isp.test",
      full_name: "Ops Engineer",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "sess-1",
    active_tenant_id: "t-1",
    active_membership_id: "mem-1",
    permissions,
    memberships: [
      {
        membership_id: "mem-1",
        tenant_id: "t-1",
        tenant_name: "Acme Fiber",
        tenant_slug: "acme",
        status: "ACTIVE",
        roles: ["OPS_OPERATOR"],
      },
    ],
  };
  return {
    status: "authenticated" as const,
    auth,
    error: null,
    login: vi.fn(),
    logout: vi.fn(),
    refresh: vi.fn(),
    switchTenant: vi.fn(),
    hasPermission: (perm: string) => permissions.includes(perm),
    hasAnyPermission: (perms: string[]) => perms.some((p) => permissions.includes(p)),
    activeMembership: auth.memberships[0],
  };
}

function setupDefaultMocks(overrides?: { recoverySummary?: RecoverySummary }) {
  mockGetReconciliationSummary.mockResolvedValue({ ok: true, status: 200, data: RECON_SUMMARY });
  mockGetRecoverySummary.mockResolvedValue({
    ok: true,
    status: 200,
    data: overrides?.recoverySummary ?? RECOVERY_SUMMARY,
  });
  mockListReconciliationFindings.mockResolvedValue({ ok: true, status: 200, data: [FINDING] });
  mockListReconciliationRuns.mockResolvedValue({ ok: true, status: 200, data: [RECON_RUN] });
  mockListRecoveryOperations.mockResolvedValue({
    ok: true,
    status: 200,
    data: [RECOVERY_OP_PENDING],
  });
  mockListRecoveryEvents.mockResolvedValue({ ok: true, status: 200, data: [RECOVERY_EVENT] });
  mockListStuckJobs.mockResolvedValue({ ok: true, status: 200, data: STUCK_REPORT });
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("OperationsPage (M12.7)", () => {
  it("enforces independent permissions: ops.read alone hides all mutating actions and ops.recover does not grant manual replay approval", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read"]));

    const { unmount } = render(<OperationsPage />);

    expect(await screen.findByText(/Payment settled amount exceeds total allocations/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run Reconciliation/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run Recovery Sweep/i })).not.toBeInTheDocument();

    // Open finding inspect modal — Save review must not be rendered without ops.reconcile
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    expect(await screen.findByText(/never mutates financial or subscription records/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Save review/i })).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    // Switch to Recovery Operations — Cancel must not be rendered without ops.recover
    await user.click(screen.getByRole("tab", { name: /Recovery Operations/i }));
    expect(await screen.findByText("RETRY_PROVISIONING_JOB")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument();

    // Switch to Manual Replay Approvals — Approve & Replay must not be rendered without ops.recover.approve
    await user.click(screen.getByRole("tab", { name: /Manual Replay Approvals/i }));
    expect(await screen.findByText("PROVISION_PPPOE")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve & Replay/i })).not.toBeInTheDocument();

    unmount();

    // Now test ops.read + ops.recover (WITHOUT ops.recover.approve or ops.reconcile)
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.recover"]));
    render(<OperationsPage />);

    expect(await screen.findByRole("button", { name: /Run Recovery Sweep/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run Reconciliation/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Manual Replay Approvals/i }));
    expect(await screen.findByText("PROVISION_PPPOE")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve & Replay/i })).not.toBeInTheDocument();
  });

  it("requires confirmation for reconciliation runs and surfaces 409 reconciliation_already_running as an amber conflict alert", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.reconcile"]));
    mockTriggerReconciliationRun.mockResolvedValue({
      ok: false,
      status: 409,
      errorCode: "reconciliation_already_running",
      error: "A reconciliation run is already active for this tenant.",
    });

    render(<OperationsPage />);

    const runBtn = await screen.findByRole("button", { name: /Run Reconciliation/i });
    await user.click(runBtn);

    expect(await screen.findByText(/Run tenant reconciliation\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Start reconciliation" }));

    await waitFor(() => {
      expect(mockTriggerReconciliationRun).toHaveBeenCalledWith({ batch_size: 200 });
    });

    expect(await screen.findByText(/reconciliation_already_running/i)).toBeInTheDocument();
  });

  it("submits finding review updates without mutating financial records", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.reconcile"]));
    mockReviewReconciliationFinding.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...FINDING, resolution_status: "RESOLVED", resolution_notes: "Verified receipt" },
    });

    render(<OperationsPage />);

    await user.click(await screen.findByRole("button", { name: "Inspect" }));
    await user.selectOptions(screen.getByLabelText(/Review status/i), "RESOLVED");
    await user.type(screen.getByLabelText(/Review notes/i), "Verified receipt");
    await user.click(screen.getByRole("button", { name: /Save review/i }));

    await waitFor(() => {
      expect(mockReviewReconciliationFinding).toHaveBeenCalledWith(FINDING.id, {
        resolution_status: "RESOLVED",
        resolution_notes: "Verified receipt",
      });
    });

    expect(
      await screen.findByText(/Finding PAYMENT_ALLOCATION_MISMATCH marked RESOLVED/i)
    ).toBeInTheDocument();
  });

  it("runs bounded recovery sweep (<=25), inspects append-only events, and confirms operation cancellation with a reason", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.recover"]));
    mockTriggerRecoverySweep.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        detection: { enqueued: 1 },
        supersession: { superseded: 0 },
        execution: { executed: 1, succeeded: 1 },
      },
    });
    mockCancelRecoveryOperation.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...RECOVERY_OP_PENDING, status: "CANCELLED" },
    });

    render(<OperationsPage />);

    // Bounded recovery sweep
    await user.click(await screen.findByRole("button", { name: /Run Recovery Sweep/i }));
    expect(await screen.findByText(/up to 25 eligible automatic recovery operations/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Run recovery sweep" }));

    await waitFor(() => {
      expect(mockTriggerRecoverySweep).toHaveBeenCalledWith(25);
    });
    expect(await screen.findByText(/Bounded Recovery Sweep Outcome/i)).toBeInTheDocument();

    // Recovery Operations tab -> Events & Cancel
    await user.click(screen.getByRole("tab", { name: /Recovery Operations/i }));
    await user.click(await screen.findByRole("button", { name: "Events" }));
    expect(await screen.findByText("ENQUEUED")).toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.type(screen.getByLabelText(/Cancellation reason/i), "Router under maintenance");
    await user.click(screen.getByRole("button", { name: /Continue to confirmation/i }));
    expect(await screen.findByText(/Confirm operation cancellation\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cancel operation" }));

    await waitFor(() => {
      expect(mockCancelRecoveryOperation).toHaveBeenCalledWith(
        RECOVERY_OP_PENDING.id,
        "Router under maintenance"
      );
    });
  });

  it("gates manual dead-letter replay behind ops.recover.approve with reason + confirmation and handles 409 policy rejection", async () => {
    const user = userEvent.setup();
    setupDefaultMocks({
      recoverySummary: { ...RECOVERY_SUMMARY, circuit_breaker_open: true },
    });
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.recover.approve"]));
    mockApproveDeadLetterJobReplay.mockResolvedValue({
      ok: false,
      status: 409,
      errorCode: "recovery_policy_rejected",
      error: "Provisioning job is no longer in DEAD_LETTER state.",
    });

    render(<OperationsPage />);

    // Circuit breaker alert banner must be visible
    expect(await screen.findByText(/Recovery circuit breaker is OPEN/i)).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Manual Replay Approvals/i }));
    await user.click(await screen.findByRole("button", { name: /Approve & Replay/i }));

    await user.type(screen.getByLabelText(/Approval reason/i), "Router connectivity restored");
    await user.click(screen.getByRole("button", { name: /Continue to confirmation/i }));
    expect(await screen.findByText(/Approve & replay dead-letter\/failed item\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve & replay" }));

    await waitFor(() => {
      expect(mockApproveDeadLetterJobReplay).toHaveBeenCalledWith("job-dead-1111-2222", {
        reason: "Router connectivity restored",
        execute_now: true,
      });
    });

    expect(await screen.findByText(/recovery_policy_rejected/i)).toBeInTheDocument();
  });
});
