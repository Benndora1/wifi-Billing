import type { AuthState } from "@wiflow/types";

export type NavIconKey =
  | "overview"
  | "customers"
  | "packages"
  | "subscriptions"
  | "payments"
  | "network"
  | "operations"
  | "incidents"
  | "reports"
  | "settings"
  | "platform";

export interface NavItem {
  id: NavIconKey;
  label: string;
  href: string;
  /** If provided, user must hold at least one of these tenant permissions. */
  requiredAnyPermissions?: string[];
  /** Restrict item strictly to platform administrators. */
  platformAdminOnly?: boolean;
  /** Short badge text (e.g. for deferred modules). */
  badge?: string;
}

export const PAYMENTS_ROUTE_PERMISSIONS = [
  "payments.read",
  "payments.manage",
  "payments.refund",
  "payments.reconcile",
] as const;

export const NETWORK_ROUTE_PERMISSIONS = [
  "network.routers.read",
  "network.routers.manage",
  "network.routers.check",
  "network.sites.read",
  "network.sites.manage",
  "ops.read",
] as const;

export const PRIMARY_NAV_ITEMS: NavItem[] = [
  {
    id: "overview",
    label: "Overview",
    href: "/dashboard",
  },
  {
    id: "customers",
    label: "Customers",
    href: "/dashboard/customers",
    requiredAnyPermissions: ["customers.read", "customers.manage"],
  },
  {
    id: "packages",
    label: "Packages",
    href: "/dashboard/packages",
    requiredAnyPermissions: [
      "packages.read",
      "packages.manage",
      "vouchers.read",
      "vouchers.manage",
    ],
  },
  {
    id: "subscriptions",
    label: "Subscriptions",
    href: "/dashboard/subscriptions",
    requiredAnyPermissions: ["subscriptions.read", "subscriptions.manage"],
  },
  {
    id: "payments",
    label: "Payments",
    href: "/dashboard/payments",
    requiredAnyPermissions: [...PAYMENTS_ROUTE_PERMISSIONS],
  },
  {
    id: "network",
    label: "Network",
    href: "/dashboard/network",
    requiredAnyPermissions: [...NETWORK_ROUTE_PERMISSIONS],
  },
  {
    id: "operations",
    label: "Operations",
    href: "/dashboard/operations",
    requiredAnyPermissions: [
      "ops.read",
      "ops.reconcile",
      "ops.recover",
      "ops.recover.approve",
    ],
  },
  {
    id: "incidents",
    label: "Incidents & NOC",
    href: "/dashboard/incidents",
    requiredAnyPermissions: [
      "ops.read",
      "ops.incidents.manage",
      "ops.alerts.manage",
    ],
  },
  {
    id: "reports",
    label: "Reports",
    href: "/dashboard/reports",
    requiredAnyPermissions: ["ops.read", "payments.read", "tenants.read"],
  },
  {
    id: "settings",
    label: "Settings",
    href: "/dashboard/settings",
  },
  {
    id: "platform",
    label: "Platform Tenants",
    href: "/dashboard/platform",
    platformAdminOnly: true,
  },
];

export function filterNavItemsForAuth(auth: AuthState): NavItem[] {
  const perms = new Set(auth.permissions);
  return PRIMARY_NAV_ITEMS.filter((item) => {
    if (item.platformAdminOnly) {
      return auth.user.is_platform_admin;
    }
    if (!item.requiredAnyPermissions || item.requiredAnyPermissions.length === 0) {
      return true;
    }
    return item.requiredAnyPermissions.some((code) => perms.has(code));
  });
}

const SAFE_HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/;

/**
 * Sanitize tenant primary_color before applying to inline CSS styles.
 * Always falls back to WiFiFlow default brand blue if missing or invalid.
 */
export function sanitizeHexColor(value: string | null | undefined, fallback = "#0284C7"): string {
  if (!value) return fallback;
  const trimmed = value.trim();
  return SAFE_HEX_COLOR_RE.test(trimmed) ? trimmed : fallback;
}
