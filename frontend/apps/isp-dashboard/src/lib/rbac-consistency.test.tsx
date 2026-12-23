import type { AuthState } from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import PlatformTenantsPage from "@/app/dashboard/platform/page";
import {
  NETWORK_ROUTE_PERMISSIONS,
  PAYMENTS_ROUTE_PERMISSIONS,
  PRIMARY_NAV_ITEMS,
  filterNavItemsForAuth,
} from "@/lib/navigation";

const mockUseAuth = vi.fn();
const mockApiRequest = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api-client", () => ({
  apiRequest: (...args: unknown[]) => mockApiRequest(...args),
}));

function makeAuth(overrides: Partial<AuthState> = {}): AuthState {
  return {
    user: {
      id: "u-1",
      email: "staff@savannah.co.ke",
      full_name: "Staff Operator",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "sess-1",
    active_tenant_id: "t-1",
    active_membership_id: "m-1",
    permissions: [],
    memberships: [],
    ...overrides,
  };
}

describe("M14.2 RBAC consistency regressions", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("keeps Payments sidebar visibility aligned with Payments page permissions", () => {
    const paymentsNav = PRIMARY_NAV_ITEMS.find((item) => item.id === "payments");
    expect(paymentsNav?.requiredAnyPermissions).toEqual([
      ...PAYMENTS_ROUTE_PERMISSIONS,
    ]);

    for (const perm of PAYMENTS_ROUTE_PERMISSIONS) {
      const items = filterNavItemsForAuth(makeAuth({ permissions: [perm] }));
      expect(items.some((i) => i.id === "payments")).toBe(true);
    }

    const noPermItems = filterNavItemsForAuth(
      makeAuth({ permissions: ["customers.read"] })
    );
    expect(noPermItems.some((i) => i.id === "payments")).toBe(false);
  });

  it("keeps Network sidebar visibility aligned with Network page permissions", () => {
    const networkNav = PRIMARY_NAV_ITEMS.find((item) => item.id === "network");
    expect(networkNav?.requiredAnyPermissions).toEqual([
      ...NETWORK_ROUTE_PERMISSIONS,
    ]);

    for (const perm of NETWORK_ROUTE_PERMISSIONS) {
      const items = filterNavItemsForAuth(makeAuth({ permissions: [perm] }));
      expect(items.some((i) => i.id === "network")).toBe(true);
    }

    const noPermItems = filterNavItemsForAuth(
      makeAuth({ permissions: ["payments.read"] })
    );
    expect(noPermItems.some((i) => i.id === "network")).toBe(false);
  });

  it("does NOT fetch /api/v1/platform/tenants when a non-platform-admin opens PlatformTenantsPage", () => {
    const nonAdminAuth = makeAuth({
      permissions: ["tenants.read", "ops.read"],
    });
    mockUseAuth.mockReturnValue({
      auth: nonAdminAuth,
      workspace: null,
      loading: false,
      switchingTenant: false,
      error: null,
      hasPermission: (p: string) => nonAdminAuth.permissions.includes(p),
      hasAnyPermission: (ps: string[]) =>
        ps.some((p) => nonAdminAuth.permissions.includes(p)),
      switchTenant: vi.fn(),
      refreshAuth: vi.fn(),
      refreshWorkspace: vi.fn(),
      logout: vi.fn(),
    });

    render(<PlatformTenantsPage />);

    expect(screen.getByRole("alert")).toHaveTextContent(/access restricted/i);
    expect(mockApiRequest).not.toHaveBeenCalled();
  });

  it("fetches /api/v1/platform/tenants when a platform administrator opens PlatformTenantsPage", async () => {
    const adminAuth = makeAuth({
      user: {
        id: "u-admin",
        email: "admin@wiflow.io",
        full_name: "Platform Admin",
        is_active: true,
        is_platform_admin: true,
        email_verified: true,
      },
    });
    mockUseAuth.mockReturnValue({
      auth: adminAuth,
      workspace: null,
      loading: false,
      switchingTenant: false,
      error: null,
      hasPermission: () => false,
      hasAnyPermission: () => false,
      switchTenant: vi.fn(),
      refreshAuth: vi.fn(),
      refreshWorkspace: vi.fn(),
      logout: vi.fn(),
    });
    mockApiRequest.mockResolvedValue({
      ok: true,
      status: 200,
      data: [
        {
          id: "t-1",
          name: "Savannah Fiber",
          slug: "savannah-fiber",
          country_code: "KE",
          currency_code: "KES",
          timezone: "Africa/Nairobi",
          status: "ACTIVE",
          created_at: "2026-11-28T00:00:00Z",
          subscription: null,
        },
      ],
      error: null,
    });

    render(<PlatformTenantsPage />);

    await waitFor(() => {
      expect(mockApiRequest).toHaveBeenCalledWith("/api/v1/platform/tenants");
    });
    expect(await screen.findByText("Savannah Fiber")).toBeInTheDocument();
  });
});
