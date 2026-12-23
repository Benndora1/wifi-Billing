import type {
  AuthState,
  GatewayAccount,
  PaymentAllocation,
  PaymentRecord,
  TenantWorkspace,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import PaymentsPage from "./page";

const mockUseAuth = vi.fn();
const mockListPayments = vi.fn();
const mockListAllocations = vi.fn();
const mockListGateways = vi.fn();
const mockListRecons = vi.fn();
const mockListOutbox = vi.fn();
const mockInitiateStk = vi.fn();
const mockCreateAllocatedRefund = vi.fn();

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
  recordPaymentRefund: vi.fn(),
  listPaymentOutbox: () => mockListOutbox(),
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

describe("PaymentsPage (M12.5)", () => {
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

    // First STK attempt fails ambiguously (status 0 network timeout); retry succeeds!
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

    // Refund first fails with 503 (ambiguous), then after explicit unlock succeeds!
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

    // 1. STK Push idempotency preservation across ambiguous retry.
    await user.click(screen.getByRole("button", { name: /initiate stk push/i }));
    await user.type(screen.getByLabelText("Payer phone (E.164)"), "+256700000001");
    await user.type(screen.getByLabelText("Amount"), "25000");
    await user.click(screen.getByRole("button", { name: /continue to confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Send STK Push" }));

    await waitFor(() => {
      expect(screen.getByText(/Ambiguous network\/server outcome/i)).toBeInTheDocument();
    });

    // Retry with same key!
    await user.click(screen.getByRole("button", { name: /retry with same key/i }));
    await user.click(screen.getByRole("button", { name: "Send STK Push" }));

    await waitFor(() => {
      expect(screen.getByText(/STK Push submitted/i)).toBeInTheDocument();
    });
    expect(mockInitiateStk).toHaveBeenCalledTimes(2);
    const firstKey = mockInitiateStk.mock.calls[0][1];
    const secondKey = mockInitiateStk.mock.calls[1][1];
    expect(firstKey).toBe(secondKey);
    expect(firstKey).toMatch(/^stk-/);

    await user.click(screen.getByRole("button", { name: "Done" }));

    // 2. Payment inspection + allocated refund ambiguous warning + recovery.
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByText("SUBSCRIPTION_PURCHASE")).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText("Reason (required)"), "Duplicate debit");
    await user.click(screen.getByRole("button", { name: /continue to refund confirmation/i }));
    await user.click(screen.getByRole("button", { name: "Record refund" }));

    // Ambiguous 503 triggers prominent warning and locks submit until operator acknowledges!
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
  });

  it("hides STK Push and Refund form when user only has payments.read", async () => {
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
    mockListGateways.mockResolvedValue({ ok: true, status: 200, data: [], error: null, errorCode: null });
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
  });
});
