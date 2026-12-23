"use client";

import type { IncidentNotification } from "@wiflow/types";
import {
  Activity,
  AlertOctagon,
  BarChart3,
  Bell,
  Building2,
  ChevronDown,
  CreditCard,
  LayoutDashboard,
  LogOut,
  Menu,
  Package,
  PanelLeftClose,
  PanelLeftOpen,
  Radio,
  Repeat,
  Settings,
  ShieldCheck,
  Users,
  Wifi,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { ErrorBanner, Skeleton, StatusBadge, toneForStatus } from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { listInAppInbox } from "@/lib/api/incidents";
import { useFocusTrap } from "@/lib/focus-trap";
import {
  filterNavItemsForAuth,
  sanitizeHexColor,
  type NavIconKey,
  type NavItem,
} from "@/lib/navigation";

const NAV_ICONS: Record<NavIconKey, typeof LayoutDashboard> = {
  overview: LayoutDashboard,
  customers: Users,
  packages: Package,
  subscriptions: Repeat,
  payments: CreditCard,
  network: Radio,
  operations: Activity,
  incidents: AlertOctagon,
  reports: BarChart3,
  settings: Settings,
  platform: Building2,
};

function isNavItemActive(pathname: string, href: string): boolean {
  if (href === "/dashboard") {
    return pathname === "/dashboard";
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

function SidebarNavList({
  items,
  pathname,
  collapsed,
  onNavigate,
}: {
  items: NavItem[];
  pathname: string;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  return (
    <nav aria-label="Main navigation" className="space-y-1 px-2.5 py-4">
      {items.map((item) => {
        const Icon = NAV_ICONS[item.id];
        const active = isNavItemActive(pathname, item.href);
        return (
          <Link
            key={item.id}
            href={item.href}
            onClick={onNavigate}
            aria-current={active ? "page" : undefined}
            title={collapsed ? item.label : undefined}
            className={`group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
              active
                ? "bg-sky-50 text-sky-700 ring-1 ring-inset ring-sky-200/70"
                : "text-slate-700 hover:bg-slate-100 hover:text-slate-900"
            } ${collapsed ? "justify-center px-2" : ""}`}
          >
            <Icon
              className={`h-4 w-4 shrink-0 ${
                active ? "text-sky-600" : "text-slate-400 group-hover:text-slate-600"
              }`}
              aria-hidden="true"
            />
            {!collapsed && <span className="truncate">{item.label}</span>}
          </Link>
        );
      })}
    </nav>
  );
}

export function DashboardShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const {
    auth,
    workspace,
    loading,
    switchingTenant,
    error,
    switchTenant,
    refreshAuth,
    logout,
  } = useAuth();

  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [unreadAlerts, setUnreadAlerts] = useState<IncidentNotification[]>([]);
  const [unreadAlertsTenant, setUnreadAlertsTenant] = useState<string | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const mobileDrawerRef = useRef<HTMLDivElement | null>(null);
  const mobileCloseBtnRef = useRef<HTMLButtonElement | null>(null);

  const canReadNocInbox = Boolean(
    auth?.active_tenant_id && auth.permissions.includes("ops.read")
  );
  const activeTenantId = auth?.active_tenant_id ?? null;

  useEffect(() => {
    if (!canReadNocInbox || !activeTenantId) return;
    let active = true;
    async function loadUnread() {
      const res = await listInAppInbox({ unread_only: true, limit: 10, offset: 0 });
      if (!active) return;
      if (res.ok && res.data) {
        setUnreadAlerts(res.data);
        setUnreadAlertsTenant(activeTenantId);
      }
    }
    void loadUnread();
    return () => {
      active = false;
    };
  }, [canReadNocInbox, activeTenantId]);

  const visibleUnreadAlerts =
    canReadNocInbox && unreadAlertsTenant === activeTenantId ? unreadAlerts : [];

  const closeMobileMenu = useCallback(() => setMobileMenuOpen(false), []);

  useFocusTrap(mobileDrawerRef, {
    open: mobileMenuOpen,
    onClose: closeMobileMenu,
    initialFocusRef: mobileCloseBtnRef,
  });

  useEffect(() => {
    if (!notificationsOpen && !profileOpen) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setNotificationsOpen(false);
        setProfileOpen(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [notificationsOpen, profileOpen]);

  const navItems = useMemo(
    () => (auth ? filterNavItemsForAuth(auth) : []),
    [auth]
  );

  const brandName =
    workspace?.settings.brand_name || workspace?.tenant.name || "WiFiFlow ISP";
  const brandColor = sanitizeHexColor(workspace?.settings.primary_color);

  if (loading) {
    return (
      <div className="flex min-h-screen bg-slate-50">
        <div className="hidden w-64 border-r border-slate-200 bg-white p-5 lg:block">
          <Skeleton className="h-7 w-32" />
          <div className="mt-8 space-y-3">
            {Array.from({ length: 8 }).map((_, idx) => (
              <Skeleton key={idx} className="h-8 w-full" />
            ))}
          </div>
        </div>
        <div className="flex-1 p-6 lg:p-8">
          <Skeleton className="h-10 w-64" />
          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {Array.from({ length: 4 }).map((_, idx) => (
              <Skeleton key={idx} className="h-28 w-full rounded-xl" />
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (!auth) {
    if (error) {
      return (
        <main className="mx-auto flex min-h-screen max-w-lg items-center justify-center p-6">
          <ErrorBanner
            title="Session check failed"
            message={error}
            onRetry={() => void refreshAuth()}
          />
        </main>
      );
    }
    return null;
  }

  const userInitials = auth.user.full_name
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() || "")
    .join("") || "U";

  return (
    <div className="flex min-h-screen bg-slate-50 text-slate-900">
      <a
        href="#dashboard-main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-sky-600 focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
      >
        Skip to main content
      </a>

      {/* Desktop Sidebar */}
      <aside
        className={`hidden shrink-0 flex-col border-r border-slate-200 bg-white transition-[width] duration-200 lg:flex ${
          sidebarCollapsed ? "w-[72px]" : "w-64"
        }`}
      >
        <div className="flex h-16 items-center justify-between border-b border-slate-200 px-3.5">
          <Link
            href="/dashboard"
            className={`flex items-center gap-2.5 overflow-hidden ${
              sidebarCollapsed ? "justify-center" : ""
            }`}
          >
            <div
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-white shadow-xs"
              style={{ backgroundColor: brandColor }}
            >
              <Wifi className="h-5 w-5" aria-hidden="true" />
            </div>
            {!sidebarCollapsed && (
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-slate-900">
                  {brandName}
                </p>
                <p className="truncate text-[11px] font-medium text-slate-500">
                  WiFiFlow Console
                </p>
              </div>
            )}
          </Link>

          <button
            type="button"
            onClick={() => setSidebarCollapsed((v) => !v)}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
          >
            {sidebarCollapsed ? (
              <PanelLeftOpen className="h-4 w-4" aria-hidden="true" />
            ) : (
              <PanelLeftClose className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        </div>

        <div className="flex-1 overflow-y-auto">
          <SidebarNavList
            items={navItems}
            pathname={pathname}
            collapsed={sidebarCollapsed}
          />
        </div>

        {!sidebarCollapsed && (
          <div className="border-t border-slate-200 p-3.5 text-xs text-slate-500">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-emerald-600" aria-hidden="true" />
              <span className="truncate font-medium text-slate-700">
                {workspace?.tenant.status || "Authenticated"}
              </span>
              {workspace?.subscription && (
                <StatusBadge
                  label={workspace.subscription.plan_name}
                  tone={toneForStatus(workspace.subscription.status)}
                />
              )}
            </div>
          </div>
        )}
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-40 flex lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
        >
          <div
            className="fixed inset-0 bg-slate-950/50 backdrop-blur-[1px]"
            aria-hidden="true"
            onClick={() => setMobileMenuOpen(false)}
          />
          <div
            ref={mobileDrawerRef}
            tabIndex={-1}
            className="relative z-50 flex w-72 max-w-[85vw] flex-col bg-white shadow-xl"
          >
            <div className="flex h-16 items-center justify-between border-b border-slate-200 px-4">
              <div className="flex items-center gap-2.5">
                <div
                  className="flex h-9 w-9 items-center justify-center rounded-lg text-white"
                  style={{ backgroundColor: brandColor }}
                >
                  <Wifi className="h-5 w-5" aria-hidden="true" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-slate-900">
                    {brandName}
                  </p>
                  <p className="truncate text-[11px] text-slate-500">
                    WiFiFlow Console
                  </p>
                </div>
              </div>
              <button
                ref={mobileCloseBtnRef}
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Close navigation menu"
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" aria-hidden="true" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto">
              <SidebarNavList
                items={navItems}
                pathname={pathname}
                collapsed={false}
                onNavigate={() => setMobileMenuOpen(false)}
              />
            </div>
          </div>
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 backdrop-blur-xs sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              className="rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden"
            >
              <Menu className="h-5 w-5" aria-hidden="true" />
            </button>

            {/* Tenant Switcher */}
            {auth.memberships.length > 0 && (
              <div className="flex items-center gap-2">
                <label htmlFor="tenant-switcher" className="sr-only">
                  Active ISP tenant
                </label>
                <select
                  id="tenant-switcher"
                  aria-label="Active ISP tenant"
                  disabled={switchingTenant}
                  value={auth.active_tenant_id || ""}
                  onChange={(e) => {
                    if (e.target.value) {
                      void switchTenant(e.target.value);
                    }
                  }}
                  className="max-w-[200px] truncate rounded-lg border border-slate-300 bg-slate-50 px-3 py-1.5 text-sm font-medium text-slate-800 hover:bg-white focus:border-sky-500 focus:bg-white focus:outline-none focus:ring-1 focus:ring-sky-500 disabled:opacity-50 sm:max-w-[260px]"
                >
                  {!auth.active_tenant_id && (
                    <option value="">Select tenant...</option>
                  )}
                  {auth.memberships.map((m) => (
                    <option key={m.membership_id} value={m.tenant_id}>
                      {m.tenant_name}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2 sm:gap-3">
            {/* Notification Area */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setNotificationsOpen((v) => !v);
                  setProfileOpen(false);
                }}
                aria-label="Notifications"
                aria-expanded={notificationsOpen}
                className="relative rounded-lg p-2 text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              >
                <Bell className="h-5 w-5" aria-hidden="true" />
                {visibleUnreadAlerts.length > 0 && (
                  <span
                    aria-label={`${visibleUnreadAlerts.length} unread NOC alerts`}
                    className="absolute right-1 top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-bold text-white"
                  >
                    {visibleUnreadAlerts.length > 9 ? "9+" : visibleUnreadAlerts.length}
                  </span>
                )}
              </button>

              {notificationsOpen && (
                <div
                  role="region"
                  aria-label="Notification center"
                  className="absolute right-0 mt-2 w-80 rounded-xl border border-slate-200 bg-white p-4 shadow-lg"
                >
                  <div className="flex items-center justify-between border-b border-slate-100 pb-2.5">
                    <p className="text-sm font-semibold text-slate-900">
                      NOC Inbox
                    </p>
                    <StatusBadge
                      label={
                        canReadNocInbox
                          ? `${visibleUnreadAlerts.length} Unread`
                          : "Restricted"
                      }
                      tone={visibleUnreadAlerts.length > 0 ? "danger" : "info"}
                    />
                  </div>
                  {!canReadNocInbox ? (
                    <p className="mt-3 text-xs leading-relaxed text-slate-600">
                      Requires the <code className="font-mono">ops.read</code>{" "}
                      permission to inspect shared NOC incident alerts.
                    </p>
                  ) : visibleUnreadAlerts.length === 0 ? (
                    <p className="mt-3 text-xs leading-relaxed text-slate-600">
                      No unread in-app NOC incident notifications for this tenant.
                    </p>
                  ) : (
                    <ul className="mt-2.5 max-h-60 divide-y divide-slate-100 overflow-y-auto text-xs">
                      {visibleUnreadAlerts.slice(0, 5).map((n) => (
                        <li key={n.id} className="py-2">
                          <p className="font-medium text-slate-900">
                            {n.event_type}
                          </p>
                          <p className="mt-0.5 truncate text-slate-600">
                            {String(n.payload_json?.title || `Incident ${n.incident_id.slice(0, 8)}`)}
                          </p>
                          <p className="mt-0.5 text-[11px] text-slate-400">
                            {new Date(n.created_at).toLocaleString()}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                  {canReadNocInbox && (
                    <div className="mt-3 border-t border-slate-100 pt-2.5 text-right">
                      <Link
                        href="/dashboard/incidents"
                        onClick={() => setNotificationsOpen(false)}
                        className="text-xs font-medium text-sky-700 hover:underline"
                      >
                        Open Incidents &amp; NOC →
                      </Link>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* User Profile & Logout Menu */}
            <div className="relative">
              <button
                type="button"
                onClick={() => {
                  setProfileOpen((v) => !v);
                  setNotificationsOpen(false);
                }}
                aria-expanded={profileOpen}
                aria-label="User account menu"
                className="flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-sm hover:bg-slate-50"
              >
                <span className="flex h-7 w-7 items-center justify-center rounded-full bg-sky-100 text-xs font-semibold text-sky-800">
                  {userInitials}
                </span>
                <span className="hidden max-w-[140px] truncate text-left text-xs font-medium text-slate-800 sm:block">
                  {auth.user.full_name}
                </span>
                <ChevronDown className="h-3.5 w-3.5 text-slate-400" aria-hidden="true" />
              </button>

              {profileOpen && (
                <div
                  role="menu"
                  className="absolute right-0 mt-2 w-64 rounded-xl border border-slate-200 bg-white p-2 shadow-lg"
                >
                  <div className="border-b border-slate-100 px-3 py-2">
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {auth.user.full_name}
                    </p>
                    <p className="truncate text-xs text-slate-500">
                      {auth.user.email}
                    </p>
                  </div>
                  <Link
                    href="/dashboard/settings"
                    role="menuitem"
                    onClick={() => setProfileOpen(false)}
                    className="mt-1 flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100"
                  >
                    <Settings className="h-4 w-4 text-slate-400" aria-hidden="true" />
                    Workspace & Sessions
                  </Link>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => void logout()}
                    className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-rose-700 hover:bg-rose-50"
                  >
                    <LogOut className="h-4 w-4 text-rose-500" aria-hidden="true" />
                    Sign out
                  </button>
                </div>
              )}
            </div>
          </div>
        </header>

        <main
          id="dashboard-main"
          className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8"
        >
          {error && <ErrorBanner message={error} className="mb-6" />}
          {/* Key child routes by active_tenant_id so switching tenants resets local state cleanly (M12.2 F1). */}
          <div key={auth.active_tenant_id || "no-tenant"}>{children}</div>
        </main>
      </div>
    </div>
  );
}
