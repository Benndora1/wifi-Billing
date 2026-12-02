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

import {
  ErrorBanner,
  Skeleton,
  StatusBadge,
  ThemeToggle,
  toneForStatus,
} from "@/components/ui";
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
                ? "bg-[var(--wf-status-info-bg)] text-[var(--wf-status-info-fg)] ring-1 ring-inset ring-[var(--wf-status-info-border)]"
                : "text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
            } ${collapsed ? "justify-center px-2" : ""}`}
          >
            <Icon
              className={`h-4 w-4 shrink-0 ${
                active
                  ? "text-brand-600 dark:text-brand-500"
                  : "text-ink-muted group-hover:text-ink-primary"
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
    workspace?.settings.brand_name || workspace?.tenant.name || "WiFlow ISP";
  const brandColor = sanitizeHexColor(workspace?.settings.primary_color);

  if (loading) {
    return (
      <div className="flex min-h-screen bg-surface-page">
        <div className="hidden w-64 border-r border-border-subtle bg-surface-card p-5 lg:block">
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

  const userInitials =
    auth.user.full_name
      .split(" ")
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase() || "")
      .join("") || "U";

  return (
    <div className="flex min-h-screen bg-surface-page text-ink-primary">
      <a
        href="#dashboard-main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-brand-600 focus:px-3 focus:py-2 focus:text-sm focus:font-medium focus:text-white"
      >
        Skip to main content
      </a>

      {/* Desktop Sidebar */}
      <aside
        className={`hidden shrink-0 flex-col border-r border-border-subtle bg-surface-card transition-[width] duration-200 lg:flex ${
          sidebarCollapsed ? "w-[72px]" : "w-64"
        }`}
      >
        <div className="flex h-16 items-center justify-between border-b border-border-subtle px-3.5">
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
                <p className="truncate text-sm font-semibold text-ink-primary">
                  {brandName}
                </p>
                <p className="truncate text-[11px] font-medium text-ink-muted">
                  WiFlow Console
                </p>
              </div>
            )}
          </Link>

          <button
            type="button"
            onClick={() => setSidebarCollapsed((v) => !v)}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-hover hover:text-ink-primary"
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
          <div className="border-t border-border-subtle p-3.5 text-xs text-ink-muted">
            <div className="flex items-center gap-2">
              <ShieldCheck
                className="h-4 w-4 text-[var(--wf-status-success-dot)]"
                aria-hidden="true"
              />
              <span className="truncate font-medium text-ink-secondary">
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
            className="fixed inset-0 bg-navy-950/60 backdrop-blur-[1px]"
            aria-hidden="true"
            onClick={() => setMobileMenuOpen(false)}
          />
          <div
            ref={mobileDrawerRef}
            tabIndex={-1}
            className="relative z-50 flex w-72 max-w-[85vw] flex-col border-r border-border-subtle bg-surface-card shadow-xl"
          >
            <div className="flex h-16 items-center justify-between border-b border-border-subtle px-4">
              <div className="flex items-center gap-2.5">
                <div
                  className="flex h-9 w-9 items-center justify-center rounded-lg text-white"
                  style={{ backgroundColor: brandColor }}
                >
                  <Wifi className="h-5 w-5" aria-hidden="true" />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-ink-primary">
                    {brandName}
                  </p>
                  <p className="truncate text-[11px] text-ink-muted">
                    WiFlow Console
                  </p>
                </div>
              </div>
              <button
                ref={mobileCloseBtnRef}
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                aria-label="Close navigation menu"
                className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-hover"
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
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-border-subtle bg-surface-card/95 px-4 backdrop-blur-xs sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              aria-label="Open navigation menu"
              className="rounded-lg p-2 text-ink-secondary hover:bg-surface-hover lg:hidden"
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
                  className="max-w-[200px] truncate rounded-lg border border-border-strong bg-surface-subtle px-3 py-1.5 text-sm font-medium text-ink-primary hover:bg-surface-hover focus:border-brand-500 focus:bg-surface-card focus:outline-none focus:ring-1 focus:ring-brand-500 disabled:opacity-50 sm:max-w-[260px]"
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
            <ThemeToggle compact />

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
                className="relative rounded-lg p-2 text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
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
                  className="absolute right-0 mt-2 w-80 rounded-xl border border-border-subtle bg-surface-card p-4 shadow-lg"
                >
                  <div className="flex items-center justify-between border-b border-border-subtle pb-2.5">
                    <p className="text-sm font-semibold text-ink-primary">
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
                    <p className="mt-3 text-xs leading-relaxed text-ink-secondary">
                      Requires the <code className="font-mono">ops.read</code>{" "}
                      permission to inspect shared NOC incident alerts.
                    </p>
                  ) : visibleUnreadAlerts.length === 0 ? (
                    <p className="mt-3 text-xs leading-relaxed text-ink-secondary">
                      No unread in-app NOC incident notifications for this tenant.
                    </p>
                  ) : (
                    <ul className="mt-2.5 max-h-60 divide-y divide-border-subtle overflow-y-auto text-xs">
                      {visibleUnreadAlerts.slice(0, 5).map((n) => (
                        <li key={n.id} className="py-2">
                          <p className="font-medium text-ink-primary">
                            {n.event_type}
                          </p>
                          <p className="mt-0.5 truncate text-ink-secondary">
                            {String(
                              n.payload_json?.title ||
                                `Incident ${n.incident_id.slice(0, 8)}`
                            )}
                          </p>
                          <p className="mt-0.5 text-[11px] text-ink-muted">
                            {new Date(n.created_at).toLocaleString()}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
                  {canReadNocInbox && (
                    <div className="mt-3 border-t border-border-subtle pt-2.5 text-right">
                      <Link
                        href="/dashboard/incidents"
                        onClick={() => setNotificationsOpen(false)}
                        className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-500"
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
                className="flex items-center gap-2 rounded-lg border border-border-subtle bg-surface-card px-2.5 py-1.5 text-sm hover:bg-surface-hover"
              >
                <span className="flex h-7 w-7 items-center justify-center rounded-full bg-[var(--wf-status-info-bg)] text-xs font-semibold text-[var(--wf-status-info-fg)]">
                  {userInitials}
                </span>
                <span className="hidden max-w-[140px] truncate text-left text-xs font-medium text-ink-primary sm:block">
                  {auth.user.full_name}
                </span>
                <ChevronDown
                  className="h-3.5 w-3.5 text-ink-muted"
                  aria-hidden="true"
                />
              </button>

              {profileOpen && (
                <div
                  role="menu"
                  className="absolute right-0 mt-2 w-64 rounded-xl border border-border-subtle bg-surface-card p-2 shadow-lg"
                >
                  <div className="border-b border-border-subtle px-3 py-2">
                    <p className="truncate text-sm font-semibold text-ink-primary">
                      {auth.user.full_name}
                    </p>
                    <p className="truncate text-xs text-ink-muted">
                      {auth.user.email}
                    </p>
                  </div>
                  <Link
                    href="/dashboard/settings"
                    role="menuitem"
                    onClick={() => setProfileOpen(false)}
                    className="mt-1 flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-ink-secondary hover:bg-surface-hover hover:text-ink-primary"
                  >
                    <Settings className="h-4 w-4 text-ink-muted" aria-hidden="true" />
                    Workspace &amp; Sessions
                  </Link>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => void logout()}
                    className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-[var(--wf-status-danger-fg)] hover:bg-[var(--wf-status-danger-bg)]"
                  >
                    <LogOut className="h-4 w-4" aria-hidden="true" />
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
