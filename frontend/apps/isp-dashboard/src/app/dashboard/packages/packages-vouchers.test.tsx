import type {
  AuthState,
  BandwidthProfile,
  InternetPackage,
  VoucherBatch,
  VoucherSummary,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import PackagesPage from "./page";

const mockUseAuth = vi.fn();
const mockListProfiles = vi.fn();
const mockListPackages = vi.fn();
const mockListBatches = vi.fn();
const mockCreateBatch = vi.fn();
const mockListBatchVouchers = vi.fn();
const mockRevokeVoucher = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/packages", () => ({
  listBandwidthProfiles: () => mockListProfiles(),
  createBandwidthProfile: vi.fn(),
  updateBandwidthProfile: vi.fn(),
  listInternetPackages: () => mockListPackages(),
  createInternetPackage: vi.fn(),
  updateInternetPackage: vi.fn(),
}));

vi.mock("@/lib/api/vouchers", () => ({
  listVoucherBatches: () => mockListBatches(),
  createVoucherBatch: (payload: unknown) => mockCreateBatch(payload),
  listBatchVouchers: (id: string) => mockListBatchVouchers(id),
  revokeVoucher: (id: string) => mockRevokeVoucher(id),
}));

const PROFILE: BandwidthProfile = {
  id: "bw-1",
  tenant_id: "t-1",
  name: "10 Mbps Home",
  code: "BW_10M",
  download_kbps: 10000,
  upload_kbps: 5000,
  burst_download_kbps: null,
  burst_upload_kbps: null,
  priority: 8,
  status: "ACTIVE",
  created_at: "2026-11-28T10:00:00Z",
};

const PKG: InternetPackage = {
  id: "pkg-1",
  tenant_id: "t-1",
  bandwidth_profile_id: "bw-1",
  name: "24-Hour Hotspot Pass",
  code: "PASS_24H",
  description: null,
  package_type: "TIME_BASED",
  price: "100.00",
  currency_code: "KES",
  validity_minutes: 1440,
  validity_start_policy: "FIRST_AUTHENTICATION",
  data_allowance_mb: null,
  is_unlimited: false,
  fair_usage_policy: null,
  concurrent_session_limit: 1,
  renewal_policy: "MANUAL",
  version: 1,
  status: "ACTIVE",
  created_at: "2026-11-28T10:00:00Z",
  updated_at: "2026-11-28T10:00:00Z",
};

const BATCH: VoucherBatch = {
  id: "b-1",
  tenant_id: "t-1",
  internet_package_id: "pkg-1",
  package_snapshot_id: "snap-1",
  name: "Kiosk Batch Nov",
  code_prefix: "WIFI",
  quantity: 2,
  code_length: 10,
  expires_at: null,
  status: "ACTIVE",
  created_at: "2026-11-28T10:00:00Z",
};

const VOUCHERS: VoucherSummary[] = [
  {
    id: "v-1",
    batch_id: "b-1",
    code_hint: "WIFI-****-9A2B",
    status: "UNUSED",
    expires_at: null,
    redeemed_at: null,
    redeemed_network_account_id: null,
    created_at: "2026-11-28T10:00:00Z",
  },
];

describe("PackagesPage & Vouchers (M12.4)", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("renders packages, generates voucher batch with ephemeral one-time codes, and revokes masked voucher", async () => {
    const user = userEvent.setup();
    const permissions = ["packages.read", "packages.manage", "vouchers.read", "vouchers.manage"];
    const auth: AuthState = {
      user: {
        id: "u-1",
        email: "owner@savannah.co.ke",
        full_name: "Owner",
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

    mockListProfiles.mockResolvedValue({ ok: true, status: 200, data: [PROFILE], error: null, errorCode: null });
    mockListPackages.mockResolvedValue({ ok: true, status: 200, data: [PKG], error: null, errorCode: null });
    mockListBatches.mockResolvedValue({ ok: true, status: 200, data: [BATCH], error: null, errorCode: null });
    mockCreateBatch.mockResolvedValue({
      ok: true,
      status: 201,
      data: { batch: BATCH, printable_codes: ["WIFI-ONE-TIME-1111"] },
      error: null,
      errorCode: null,
    });
    mockListBatchVouchers.mockResolvedValue({
      ok: true,
      status: 200,
      data: VOUCHERS,
      error: null,
      errorCode: null,
    });
    mockRevokeVoucher.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...VOUCHERS[0], status: "REVOKED" },
      error: null,
      errorCode: null,
    });

    render(<PackagesPage />);

    await waitFor(() => {
      expect(screen.getByText("24-Hour Hotspot Pass")).toBeInTheDocument();
    });
    expect(screen.getByText("10 Mbps ↓ / 5 Mbps ↑")).toBeInTheDocument();

    // Switch to Voucher Batches tab.
    await user.click(screen.getByRole("tab", { name: /voucher batches/i }));
    expect(screen.getByText("Kiosk Batch Nov")).toBeInTheDocument();

    // Generate batch -> one-time code appears in modal, never stored in localStorage, cleared on close.
    await user.click(screen.getByRole("button", { name: /generate batch/i }));
    await user.type(screen.getByLabelText("Batch name"), "Promo Batch");
    await user.click(screen.getByRole("button", { name: "Generate batch" }));

    await waitFor(() => {
      expect(screen.getByText("WIFI-ONE-TIME-1111")).toBeInTheDocument();
    });
    expect(window.localStorage.length).toBe(0);
    await user.click(screen.getByRole("button", { name: "Close modal" }));
    expect(screen.queryByText("WIFI-ONE-TIME-1111")).not.toBeInTheDocument();

    // Inspect batch vouchers (masked hints only) and revoke via ConfirmDialog.
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByText("WIFI-****-9A2B")).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: "Revoke" }));
    await user.click(screen.getByRole("button", { name: "Revoke voucher" }));
    await waitFor(() => {
      expect(mockRevokeVoucher).toHaveBeenCalledWith("v-1");
    });
  });
});
