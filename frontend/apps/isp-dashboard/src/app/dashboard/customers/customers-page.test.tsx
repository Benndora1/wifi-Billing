import type { AuthState, Customer, CustomerContact, NetworkAccount } from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import CustomersPage from "./page";

const mockUseAuth = vi.fn();
const mockListCustomers = vi.fn();
const mockCreateCustomer = vi.fn();
const mockListContacts = vi.fn();
const mockListAccounts = vi.fn();
const mockCreateAccount = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/customers", () => ({
  listCustomers: () => mockListCustomers(),
  createCustomer: (payload: unknown) => mockCreateCustomer(payload),
  listCustomerContacts: (id: string) => mockListContacts(id),
  addCustomerContact: vi.fn(),
  listCustomerNetworkAccounts: (id: string) => mockListAccounts(id),
  createCustomerNetworkAccount: (id: string, payload: unknown) =>
    mockCreateAccount(id, payload),
}));

const SAMPLE_CUSTOMER: Customer = {
  id: "c-1",
  tenant_id: "t-1",
  customer_code: "CUST-101",
  full_name: "Grace Wanjiku",
  primary_phone_e164: "+254712345678",
  email: "grace@example.com",
  customer_type: "REGISTERED",
  status: "ACTIVE",
  notes: null,
  created_at: "2026-11-28T10:00:00Z",
};

const SAMPLE_CONTACTS: CustomerContact[] = [
  {
    id: "ct-1",
    tenant_id: "t-1",
    customer_id: "c-1",
    contact_type: "WHATSAPP",
    value: "+254712345678",
    is_primary: true,
    created_at: "2026-11-28T10:00:00Z",
  },
];

const SAMPLE_ACCOUNTS: NetworkAccount[] = [
  {
    id: "na-1",
    tenant_id: "t-1",
    customer_id: "c-1",
    site_id: null,
    account_type: "PPPOE",
    username: "grace.home",
    status: "ACTIVE",
    created_at: "2026-11-28T10:00:00Z",
  },
];

function setupAuth(permissions: string[]) {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "admin@savannah.co.ke",
      full_name: "Admin",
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

describe("CustomersPage (M12.4)", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("lists customers, validates E.164 creation, and inspects contacts & network accounts", async () => {
    const user = userEvent.setup();
    setupAuth(["customers.read", "customers.manage"]);
    mockListCustomers.mockResolvedValue({
      ok: true,
      status: 200,
      data: [SAMPLE_CUSTOMER],
      error: null,
      errorCode: null,
    });
    mockListContacts.mockResolvedValue({
      ok: true,
      status: 200,
      data: SAMPLE_CONTACTS,
      error: null,
      errorCode: null,
    });
    mockListAccounts.mockResolvedValue({
      ok: true,
      status: 200,
      data: SAMPLE_ACCOUNTS,
      error: null,
      errorCode: null,
    });
    mockCreateCustomer.mockResolvedValue({
      ok: true,
      status: 201,
      data: { ...SAMPLE_CUSTOMER, id: "c-2", full_name: "Brian Kamau" },
      error: null,
      errorCode: null,
    });

    render(<CustomersPage />);

    await waitFor(() => {
      expect(screen.getByText("Grace Wanjiku")).toBeInTheDocument();
    });

    // No unsupported Edit / Delete buttons exist on customer rows.
    expect(screen.queryByRole("button", { name: /delete/i })).not.toBeInTheDocument();

    // Open New Customer modal and verify E.164 phone validation.
    await user.click(screen.getByRole("button", { name: /new customer/i }));
    await user.type(screen.getByLabelText("Full name"), "Brian Kamau");
    await user.type(screen.getByLabelText("Phone (E.164)"), "0712345678");
    await user.click(screen.getByRole("button", { name: /create customer/i }));
    expect(screen.getByText(/E\.164 format/i)).toBeInTheDocument();
    expect(mockCreateCustomer).not.toHaveBeenCalled();

    // Fix phone to E.164 and submit.
    await user.clear(screen.getByLabelText("Phone (E.164)"));
    await user.type(screen.getByLabelText("Phone (E.164)"), "+254712345679");
    await user.click(screen.getByRole("button", { name: /create customer/i }));
    await waitFor(() => {
      expect(mockCreateCustomer).toHaveBeenCalledTimes(1);
    });

    // Inspect customer details (contacts & network accounts).
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    await waitFor(() => {
      expect(screen.getByText("grace.home")).toBeInTheDocument();
    });
    expect(screen.getByText("WHATSAPP")).toBeInTheDocument();
  });

  it("hides creation controls when user only has customers.read", async () => {
    setupAuth(["customers.read"]);
    mockListCustomers.mockResolvedValue({
      ok: true,
      status: 200,
      data: [SAMPLE_CUSTOMER],
      error: null,
      errorCode: null,
    });

    render(<CustomersPage />);
    await waitFor(() => {
      expect(screen.getByText("Grace Wanjiku")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /new customer/i })).not.toBeInTheDocument();
  });
});
