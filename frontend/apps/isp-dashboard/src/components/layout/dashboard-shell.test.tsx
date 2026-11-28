import type { AuthState, TenantWorkspace } from "@wiflow/types";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DashboardShell } from "./dashboard-shell";

const mockUseAuth = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
}));

const BASE_AUTH: AuthState = {
  user: {
    id: "u-1",
    email: "ops@savannah.co.ke",
    full_name: "Amina Otieno",
    is_active: true,
    is_platform_admin: false,
    email_verified: true,
  },
  session_id: "sess-1",
  active_tenant_id: "t-1",
  active_membership_id: "m-1",
  permissions: ["tenants.read", "customers.read", "network.routers.read"],
  memberships: [
    {
      membership_id: "m-1",
      tenant_id: "t-1",
      tenant_name: "Savannah Fiber",
      tenant_slug: "savannah-fiber",
      status: "ACTIVE",
      roles: ["noc_operator"],
    },
    {
      membership_id: "m-2",
      tenant_id: "t-2",
      tenant_name: "Rift Broadband",
      tenant_slug: "rift-broadband",
      status: "ACTIVE",
      roles: ["support_agent"],
    },
  ],
};

const BASE_WORKSPACE: TenantWorkspace = {
  tenant: {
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
  settings: {
    brand_name: "Savannah Fiber",
    support_email: "support@savannah.co.ke",
    support_phone_e164: "+254700000001",
    primary_color: "#0284C7",
    logo_url: null,
    portal_welcome_message: null,
  },
  subscription: null,
};

describe("DashboardShell", () => {
  it("renders permission-aware navigation, supports tenant switching, mobile drawer, and logout", async () => {
    const user = userEvent.setup();
    const switchTenant = vi.fn().mockResolvedValue(true);
    const logout = vi.fn().mockResolvedValue(undefined);

    mockUseAuth.mockReturnValue({
      auth: BASE_AUTH,
      workspace: BASE_WORKSPACE,
      loading: false,
      switchingTenant: false,
      error: null,
      hasPermission: (p: string) => BASE_AUTH.permissions.includes(p),
      hasAnyPermission: (ps: string[]) => ps.some((p) => BASE_AUTH.permissions.includes(p)),
      switchTenant,
      refreshAuth: vi.fn(),
      refreshWorkspace: vi.fn(),
      logout,
    });

    render(
      <DashboardShell>
        <div>Overview Body</div>
      </DashboardShell>
    );

    // Permitted items are visible; non-permitted items (Payments, Platform Tenants) are hidden.
    expect(screen.getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Customers" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Network" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Payments" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Platform Tenants" })).not.toBeInTheDocument();

    // Tenant switcher invokes switchTenant.
    await user.selectOptions(screen.getByLabelText("Active ISP tenant"), "t-2");
    expect(switchTenant).toHaveBeenCalledWith("t-2");

    // Mobile drawer opens and closes cleanly.
    await user.click(screen.getByRole("button", { name: "Open navigation menu" }));
    const mobileDialog = screen.getByRole("dialog", { name: "Mobile navigation" });
    expect(within(mobileDialog).getByRole("link", { name: "Customers" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close navigation menu" }));
    expect(screen.queryByRole("dialog", { name: "Mobile navigation" })).not.toBeInTheDocument();

    // Profile menu -> Sign out calls logout.
    await user.click(screen.getByRole("button", { name: "User account menu" }));
    await user.click(screen.getByRole("menuitem", { name: /sign out/i }));
    expect(logout).toHaveBeenCalledTimes(1);
  });
});
