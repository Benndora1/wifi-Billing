import type {
  AuthState,
  GatewayAccount,
  PaymentAllocation,
  PaymentReconciliation,
  PaymentRecord,
  PaymentRefund,
  PesapalOperationsSummary,
  PesapalVerificationJob,
  TenantWorkspace,
} from "@wiflow/types";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PaymentsPage from "./page";

const mockUseAuth = vi.fn();
const mockListPayments = vi.fn();
const mockListAllocations = vi.fn();
const mockListGateways = vi.fn();
const mockListRecons = vi.fn();
const mockListOutbox = vi.fn();
const mockInitiateStk = vi.fn();
const mockCreateAllocatedRefund = vi.fn();
const mockGetPesapalSummary = vi.fn();
const mockListPesapalJobs = vi.fn();
const mockListPesapalReversals = vi.fn();
const mockRegisterPesapalGateway = vi.fn();
const mockRegisterPesapalIpn = vi.fn();
const mockGetPesapalReadiness = vi.fn();
const mockRotatePesapalCreds = vi.fn();
const mockUpdateReconciliation = vi.fn();
const mockReconcileIntent = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/payments", () => ({
  listPayments: () => mockListPayments(),
  listPaymentAllocations: (id: string) => mockListAllocations(id),
  listGatewayAccounts: () => mockListGateways(),
  registerGatewayAccount: vi.fn(),
  initiateStkPush: (payload: unknown, key: string) => mockInitiateStk(payload, key),
  listPaymentReconciliations: () => mockListRecons(),
  recordManualReconciliation: vi.fn(),
  updatePaymentReconciliation: (id: string, payload: unknown) =>
    mockUpdateReconciliation(id, payload),
  reconcilePaymentIntent: (intentId: string) => mockReconcileIntent(intentId),
  recordPaymentRefund: vi.fn(),
  listPaymentOutbox: () => mockListOutbox(),
  getPesapalOperationsSummary: () => mockGetPesapalSummary(),
  listPesapalVerificationJobs: (params?: unknown) => mockListPesapalJobs(params),
  listPesapalReversals: (params?: unknown) => mockListPesapalReversals(params),
  registerPesapalGateway: (payload: unknown) => mockRegisterPesapalGateway(payload),
  registerPesapalGatewayIpn: (id: string) => mockRegisterPesapalIpn(id),
  getPesapalGatewayReadiness: (id: string, probe?: boolean) =>
    mockGetPesapalReadiness(id, probe),
  rotatePesapalGatewayCredentials: (id: string, payload: unknown) =>
    mockRotatePesapalCreds(id, payload),
}));

vi.mock("@/lib/api/subscriptions", () => ({
  createAllocatedRefund: (id: string, payload: unknown) =>
    mockCreateAllocatedRefund(id, payload),
}));

const PAYMENT_UGX: PaymentRecord = {
  id: "pay-1",
  tenant_id: "t-1",
  payment_intent_id: "int-1",
  gateway_account_id: "gw-1",
  customer_id: "c-1",
  provider_code: "MPESA_DARAJA",
  provider_transaction_ref: "QWE1234567",
  callback_receipt_number: "QWE1234567",
  receipt_verification_status: "VERIFIED",
  amount: "25000.00",
  currency_code: "UGX",
  payer_phone_e164: "+256700000001",
  settlement_status: "SETTLED",
  received_at: "2026-11-28T10:00:00Z",
  created_at: "2026-11-28T10:00:00Z",
};

const PAYMENT_PESAPAL: PaymentRecord = {
  id: "pay-2",
  tenant_id: "t-1",
  payment_intent_id: "int-psp-1",
  gateway_account_id: "gw-psp-1",
  customer_id: "c-2",
  provider_code: "PESAPAL_V3",
  provider_transaction_ref: "PSP-TRACK-9001",
  callback_receipt_number: "PSP-CONF-9001",
  receipt_verification_status: "VERIFIED",
  amount: "1500.00",
  currency_code: "KES",
  payer_phone_e164: "+254711000002",
  settlement_status: "SETTLED",
  received_at: "2026-12-01T09:00:00Z",
  created_at: "2026-12-01T09:00:00Z",
};

const ALLOC: PaymentAllocation = {
  id: "alloc-1",
  tenant_id: "t-1",
  payment_id: "pay-1",
  customer_id: "c-1",
  allocation_type: "SUBSCRIPTION_PURCHASE",
  amount: "25000.00",
  currency_code: "UGX",
  target_resource_type: "subscription",
  target_resource_id: "sub-99",
  notes: null,
  created_at: "2026-11-28T10:00:00Z",
};

const GATEWAY: GatewayAccount = {
  id: "gw-1",
  tenant_id: "t-1",
  provider_code: "MPESA_DARAJA",
  environment: "SANDBOX",
  shortcode: "174379",
  shortcode_type: "PAYBILL",
  callback_base_url: "https://api.example.com",
  key_version: 1,
  is_active: true,
  created_at: "2026-11-28T10:00:00Z",
};

const PESAPAL_GATEWAY: GatewayAccount = {
  id: "gw-psp-1",
  tenant_id: "t-1",
  provider_code: "PESAPAL_V3",
  environment: "SANDBOX",
  shortcode: null,
  shortcode_type: null,
  callback_base_url: "https://api.example.com",
  provider_config_json: { branch: "Nairobi HQ", ipn_id: "ipn-001" },
  key_version: 2,
  is_active: true,
  created_at: "2026-12-01T08:00:00Z",
};

const PESAPAL_SUMMARY: PesapalOperationsSummary = {
  gateways: [
    {
      gateway_account_id: "gw-psp-1",
      environment: "SANDBOX",
      status: "SANDBOX_READY",
      checkout_allowed: true,
      is_active: true,
      has_ipn_id: true,
      ipn_id: "ipn-001",
      ipn_notification_type: "GET",
      ipn_last_error: null,
      production_approval_granted: false,
      key_version: 2,
      reason: "Sandbox gateway is configured with an active IPN ID.",
    },
  ],
  verification_jobs: {
    PENDING: 1,
    RUNNING: 0,
    COMPLETED: 4,
    FAILED: 1,
    DEAD_LETTER: 0,
    stale_running: 0,
    last_completed_at: "2026-12-01T09:05:00Z",
  },
  reconciliations: {
    OPEN: 1,
    INVESTIGATING: 0,
    RESOLVED: 2,
    DISMISSED: 0,
    DISPUTED: 0,
  },
  provider_reversals_count: 1,
  last_reversal_at: "2026-12-01T10:00:00Z",
  production_approval_granted: false,
  verification_schedule_enabled: false,
};

const VERIFICATION_JOB: PesapalVerificationJob = {
  id: "job-1",
  tenant_id: "t-1",
  gateway_account_id: "gw-psp-1",
  payment_intent_id: "int-psp-1",
  provider_code: "PESAPAL_V3",
  provider_checkout_id: "ORDER-TRACK-9001",
  status: "COMPLETED",
  attempts: 1,
  max_attempts: 5,
  next_attempt_at: "2026-12-01T09:01:00Z",
  claimed_at: "2026-12-01T09:00:30Z",
  claimed_by: "worker-1",
  lease_expires_at: null,
  last_error: null,
  last_provider_status: "COMPLETED",
  completed_at: "2026-12-01T09:01:00Z",
  created_at: "2026-12-01T09:00:00Z",
  updated_at: "2026-12-01T09:01:00Z",
};

const REVERSAL_RECORD: PaymentRefund = {
  id: "rev-1",
  tenant_id: "t-1",
  payment_id: "pay-2",
  refund_type: "PROVIDER_REVERSAL",
  amount: "1500.00",
  currency_code: "KES",
  reason: "Pesapal chargeback notification",
  status: "RECORDED",
  provider_reference: "PSP-REV-88",
  approved_by_user_id: null,
  created_at: "2026-12-01T10:00:00Z",
};

const OPEN_RECON: PaymentReconciliation = {
  id: "recon-1",
  tenant_id: "t-1",
  payment_intent_id: "int-psp-1",
  payment_id: "pay-2",
  reconciliation_type: "PESAPAL_AMOUNT_MISMATCH",
  status: "OPEN",
  discrepancy_amount: "50.00",
  currency_code: "KES",
  reason: "Settled amount differed from expected package price",
  resolution_notes: null,
  resolved_by_user_id: null,
  resolved_at: null,
  created_at: "2026-12-01T09:15:00Z",
};

function setupAuth(permissions: string[], currencyCode = "UGX") {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "finance@isp.co.ug",
      full_name: "Finance",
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
  const workspace: TenantWorkspace = {
    tenant: {
      id: "t-1",
      name: "Kampala Fiber",
      slug: "kampala-fiber",
      country_code: "UG",
      currency_code: currencyCode,
      timezone: "Africa/Kampala",
      status: "ACTIVE",
      created_at: "2026-11-28T00:00:00Z",
      subscription: null,
    },
    settings: {
      brand_name: "Kampala Fiber",
      support_email: null,
      support_phone_e164: null,
      primary_color: "#0284C7",
      logo_url: null,
      portal_welcome_message: null,
    },
    subscription: null,
  };
  mockUseAuth.mockReturnValue({
    auth,
    workspace,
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

describe("PaymentsPage (M12.5 + M14.3)", () => {
  beforeEach(() => {
    mockGetPesapalSummary.mockResolvedValue({
      ok: true,
      status: 200,
      data: PESAPAL_SUMMARY,
      error: null,
      errorCode: null,
    });
    mockListPesapalJobs.mockResolvedValue({
      ok: true,
      status: 200,
      data: [],
      error: null,
      errorCode: null,
    });
    mockListPesapalReversals.mockResolvedValue({
      ok: true,
      status: 200,
      data: [],
      error: null,
      errorCode: null,
    });
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("displays tenant currency verbatim, preserves STK Push Idempotency-Key across ambiguous retry, and guards ambiguous refund failure", async () => {
    const user = userEvent.setup();
    setupAuth(["payments.read", "payments.manage", "payments.refund", "payments.reconcile"], "UGX");

    mockListPayments.mockResolvedValue({
      ok: true,
      status: 200,
      data: [PAYMENT_UGX],
      error: null,
      errorCode: null,
    });
    mockListAllocations.mockResolvedValue({
      ok: true,
      status: 200,
      data: [ALLOC],
      error: null,
      errorCode: null,
    });
    mockListGateways.mockResolvedValue({
      ok: true,
      status: 200,
      data: [GATEWAY],
      error: null,
      errorCode: null,
    });
    mockListRecons.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockListOutbox.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });

    mockInitiateStk
      .mockResolvedValueOnce({
        ok: false,
        status: 0,
        data: null,
        error: "Network timeout",
        errorCode: "NETWORK_ERROR",
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        data: {
          id: "int-2",
          tenant_id: "t-1",
          gateway_account_id: "gw-1",
          customer_id: null,
          package_snapshot_id: null,
          idempotency_key: "preserved",
          internal_reference: "REF-001",
          expected_amount: "25000.00",
          currency_code: "UGX",
          payer_phone_e164: "+256700000001",
          provider_code: "MPESA_DARAJA",
          provider_checkout_request_id: "ws_CO_1",
          provider_merchant_request_id: "mr_1",
          status: "PENDING",
          failure_reason: null,
          expires_at: "2026-11-28T11:00:00Z",
          created_at: "2026-11-28T10:00:00Z",
        },
      });

    mockCreateAllocatedRefund
      .mockResolvedValueOnce({
        ok: false,
        status: 503,
        data: null,
        error: "Gateway timeout",
        errorCode: "API_ERROR",
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 201,
        data: {
          refund_id: "ref-777",
          payment_id: "pay-1",
          refund_type: "FULL_REFUND",
          total_amount: "25000.00",
          currency_code: "UGX",
          status: "RECORDED",
          affected_subscription_ids: ["sub-99"],
        },
      });

    render(<PaymentsPage />);

    await waitFor(() => {
      expect(screen.getByText("UGX 25000.00")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /initiate stk push/i }));
    await user.type(screen.getByLabelText("Payer phone (E.164)"), "+256700000001");
    await user.type(screen.getByLabelText("Amount"), "25000");
    await user.click(screen.getByRole("button", { name: /continue to confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Send STK Push" }));

    await waitFor(() => {
      expect(screen.getByText(/Ambiguous network\/server outcome/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /retry with same key/i }));
    await user.click(screen.getByRole("button", { name: "Send STK Push" }));

    await waitFor(() => {
      expect(screen.getByText(/STK Push submitted/i)).toBeInTheDocument();
    });
    expect(mockInitiateStk).toHaveBeenCalledTimes(2);
    expect(mockInitiateStk.mock.calls[0][1]).toBe(mockInitiateStk.mock.calls[1][1]);
    expect(mockInitiateStk.mock.calls[0][1]).toMatch(/^stk-/);

    await user.click(screen.getByRole("button", { name: "Done" }));

    await user.click(screen.getByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByText("SUBSCRIPTION_PURCHASE")).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText("Reason (required)"), "Duplicate debit");
    await user.click(screen.getByRole("button", { name: /continue to refund confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Record refund" }));

    await waitFor(() => {
      expect(screen.getByText(/Ambiguous refund outcome/i)).toBeInTheDocument();
    });
    expect(
      screen.getByRole("button", { name: /continue to refund confirmation/i })
    ).toBeDisabled();

    await user.click(
      screen.getByRole("button", { name: /I have verified status and want to unlock form/i })
    );
    await user.click(screen.getByRole("button", { name: /continue to refund confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Record refund" }));

    await waitFor(() => {
      expect(screen.getByText(/Refund recorded \(Status: RECORDED\)/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/ref-777/)).toBeInTheDocument();
  }, 15_000);

  it("hides STK Push, Refund form, and Pesapal management writes when user only has payments.read", async () => {
    const user = userEvent.setup();
    setupAuth(["payments.read"], "KES");
    mockListPayments.mockResolvedValue({
      ok: true,
      status: 200,
      data: [PAYMENT_UGX],
      error: null,
      errorCode: null,
    });
    mockListAllocations.mockResolvedValue({
      ok: true,
      status: 200,
      data: [ALLOC],
      error: null,
      errorCode: null,
    });
    mockListGateways.mockResolvedValue({
      ok: true,
      status: 200,
      data: [PESAPAL_GATEWAY],
      error: null,
      errorCode: null,
    });
    mockListRecons.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockListOutbox.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });

    render(<PaymentsPage />);
    await waitFor(() => {
      expect(screen.getByText("QWE1234567")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /initiate stk push/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByText("SUBSCRIPTION_PURCHASE")).toBeInTheDocument();
    });
    expect(
      screen.queryByRole("button", { name: /continue to refund confirmation/i })
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Close modal" }));
    await user.click(screen.getByRole("tab", { name: /Gateways/i }));
    expect(
      screen.queryByRole("button", { name: /Register Pesapal Gateway/i })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Rotate Keys/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Readiness/i })).toBeInTheDocument();
  });

  it("filters by provider, displays rich transaction lifecycle context, and renders Pesapal Ops verification jobs and reversals", async () => {
    const user = userEvent.setup();
    setupAuth(["payments.read", "payments.manage", "payments.reconcile"], "KES");

    mockListPayments.mockResolvedValue({
      ok: true,
      status: 200,
      data: [PAYMENT_UGX, PAYMENT_PESAPAL],
      error: null,
      errorCode: null,
    });
    mockListAllocations.mockResolvedValue({
      ok: true,
      status: 200,
      data: [],
      error: null,
      errorCode: null,
    });
    mockListGateways.mockResolvedValue({
      ok: true,
      status: 200,
      data: [GATEWAY, PESAPAL_GATEWAY],
      error: null,
      errorCode: null,
    });
    mockListRecons.mockResolvedValue({
      ok: true,
      status: 200,
      data: [OPEN_RECON],
      error: null,
      errorCode: null,
    });
    mockListOutbox.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockListPesapalJobs.mockResolvedValue({
      ok: true,
      status: 200,
      data: [VERIFICATION_JOB],
      error: null,
      errorCode: null,
    });
    mockListPesapalReversals.mockResolvedValue({
      ok: true,
      status: 200,
      data: [REVERSAL_RECORD],
      error: null,
      errorCode: null,
    });

    render(<PaymentsPage />);

    await waitFor(() => {
      expect(screen.getByText("PSP-TRACK-9001")).toBeInTheDocument();
    });

    // Filter ledger to PESAPAL_V3 only
    await user.selectOptions(
      screen.getByLabelText("Filter by payment provider"),
      "PESAPAL_V3"
    );
    expect(screen.getByText("PSP-TRACK-9001")).toBeInTheDocument();
    expect(screen.queryByText("QWE1234567")).not.toBeInTheDocument();

    // Open Transaction Detail Modal and verify cross-referenced lifecycle, verification job, reconciliation, and reversal
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByLabelText("Payment lifecycle summary")).toBeInTheDocument();
    });
    expect(screen.getByText("ORDER-TRACK-9001 · 1/5 attempts")).toBeInTheDocument();
    expect(
      screen.getByText(/PESAPAL_AMOUNT_MISMATCH: Settled amount differed/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/Pesapal chargeback notification/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Close modal" }));

    // Switch to Pesapal Ops tab and filter verification jobs
    await user.click(screen.getByRole("tab", { name: /Pesapal Ops/i }));
    expect(screen.getByText(/Pesapal Production Approval Gate Active/i)).toBeInTheDocument();
    expect(screen.getByText("ORDER-TRACK-9001")).toBeInTheDocument();
    expect(screen.getByText("PSP-REV-88")).toBeInTheDocument();

    await user.selectOptions(
      screen.getByLabelText("Filter verification jobs by status"),
      "FAILED"
    );
    await waitFor(() => {
      expect(mockListPesapalJobs).toHaveBeenCalledWith({ status: "FAILED" });
    });
  });

  it("supports Pesapal gateway onboarding (wiping secrets), readiness probe, IPN sync, credential rotation, and reconciliation resolution", async () => {
    const user = userEvent.setup();
    setupAuth(["payments.read", "payments.manage", "payments.reconcile"], "KES");

    mockListPayments.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
    mockListGateways.mockResolvedValue({
      ok: true,
      status: 200,
      data: [PESAPAL_GATEWAY],
      error: null,
      errorCode: null,
    });
    mockListRecons.mockResolvedValue({
      ok: true,
      status: 200,
      data: [OPEN_RECON],
      error: null,
      errorCode: null,
    });
    mockListOutbox.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });

    mockRegisterPesapalGateway.mockResolvedValue({
      ok: true,
      status: 201,
      data: {
        ...PESAPAL_GATEWAY,
        id: "gw-psp-new",
        callback_url: "https://api.example.com/api/v1/payments/callbacks/pesapal/gw-psp-new/ephemeral",
      },
      error: null,
    });
    mockGetPesapalReadiness.mockResolvedValue({
      ok: true,
      status: 200,
      data: PESAPAL_SUMMARY.gateways[0],
      error: null,
    });
    mockRegisterPesapalIpn.mockResolvedValue({
      ok: true,
      status: 200,
      data: PESAPAL_GATEWAY,
      error: null,
    });
    mockRotatePesapalCreds.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...PESAPAL_GATEWAY, key_version: 3 },
      error: null,
    });
    mockUpdateReconciliation.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        ...OPEN_RECON,
        status: "RESOLVED",
        resolution_notes: "Verified against Pesapal settlement report",
      },
      error: null,
    });

    render(<PaymentsPage />);
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /Gateways/i })).toBeInTheDocument();
    });

    // 1. Register Pesapal Gateway
    await user.click(screen.getByRole("tab", { name: /Gateways/i }));
    await user.click(screen.getByRole("button", { name: /Register Pesapal Gateway/i }));
    const registerDialog = screen.getByRole("dialog", {
      name: "Register Pesapal API 3.0 Gateway",
    });
    await user.type(within(registerDialog).getByLabelText(/Consumer Key/i), "pk_test_12345");
    await user.type(within(registerDialog).getByLabelText(/Consumer Secret/i), "sk_test_67890");
    await user.click(
      within(registerDialog).getByRole("button", { name: "Register Pesapal Gateway" })
    );

    await waitFor(() => {
      expect(mockRegisterPesapalGateway).toHaveBeenCalledTimes(1);
    });
    // Ephemeral one-time callback URL modal displayed
    expect(
      await screen.findByText(/callbacks\/pesapal\/gw-psp-new\/ephemeral/i)
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close modal" }));

    // 2. Readiness Probe + Sync IPN
    await user.click(screen.getByRole("button", { name: /Readiness/i }));
    await user.click(screen.getByRole("button", { name: /Probe Credentials/i }));
    await waitFor(() => {
      expect(mockGetPesapalReadiness).toHaveBeenCalledWith("gw-psp-1", true);
    });
    await user.click(screen.getByRole("button", { name: /Sync IPN/i }));
    await waitFor(() => {
      expect(mockRegisterPesapalIpn).toHaveBeenCalledWith("gw-psp-1");
    });
    await user.click(screen.getByRole("button", { name: "Close modal" }));

    // 3. Rotate Pesapal Credentials (requires ConfirmDialog)
    await user.click(screen.getByRole("button", { name: /Rotate Keys/i }));
    await user.type(screen.getByLabelText(/New Consumer Key/i), "pk_rot_11111");
    await user.type(screen.getByLabelText(/New Consumer Secret/i), "sk_rot_22222");
    await user.click(screen.getByRole("button", { name: "Rotate Credentials" }));
    expect(mockRotatePesapalCreds).not.toHaveBeenCalled();
    // Confirm rotation in ConfirmDialog
    const confirmBtns = screen.getAllByRole("button", { name: "Rotate Credentials" });
    await user.click(confirmBtns[confirmBtns.length - 1]);
    await waitFor(() => {
      expect(mockRotatePesapalCreds).toHaveBeenCalledWith("gw-psp-1", {
        consumer_key: "pk_rot_11111",
        consumer_secret: "sk_rot_22222",
        validate_with_provider: false,
      });
    });

    // 4. Reconciliation Resolution Workflow
    await user.click(screen.getByRole("tab", { name: /Reconciliations/i }));
    await user.click(screen.getByRole("button", { name: "Review" }));
    await user.selectOptions(screen.getByLabelText("Update Status"), "RESOLVED");
    await user.type(
      screen.getByLabelText("Resolution Notes"),
      "Verified against Pesapal settlement report"
    );
    await user.click(screen.getByRole("button", { name: "Save Resolution" }));
    await waitFor(() => {
      expect(mockUpdateReconciliation).toHaveBeenCalledWith("recon-1", {
        status: "RESOLVED",
        resolution_notes: "Verified against Pesapal settlement report",
      });
    });
  }, 15_000);

  it("does not trigger payments.read endpoints when user only holds payments.reconcile", () => {
    setupAuth(["payments.reconcile"], "KES");

    render(<PaymentsPage />);

    expect(screen.getByText(/Limited payment ledger visibility/i)).toBeInTheDocument();
    expect(mockListPayments).not.toHaveBeenCalled();
    expect(mockGetPesapalSummary).not.toHaveBeenCalled();
    expect(mockListPesapalJobs).not.toHaveBeenCalled();
    expect(mockListPesapalReversals).not.toHaveBeenCalled();
  });
});
