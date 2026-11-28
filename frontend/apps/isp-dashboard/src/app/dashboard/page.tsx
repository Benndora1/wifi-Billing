"use client";

import {
  Activity,
  Building2,
  CreditCard,
  Radio,
  ShieldCheck,
  Users,
} from "lucide-react";
import Link from "next/link";

import {
  EmptyState,
  KpiCard,
  PageHeader,
  StatusBadge,
  toneForStatus,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";

export default function DashboardOverviewPage() {
  const { auth, workspace, switchTenant, switchingTenant } = useAuth();

  if (!auth) return null;

  const activeMembership = auth.memberships.find(
    (m) => m.tenant_id === auth.active_tenant_id
  );

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="ISP Operations Console"
        title={workspace?.settings.brand_name || workspace?.tenant.name || "Workspace Overview"}
        description="Authenticated multi-tenant control plane backed by PostgreSQL FORCE RLS and RBAC."
        actions={
          workspace && (
            <StatusBadge
              label={workspace.tenant.status}
              tone={toneForStatus(workspace.tenant.status)}
              dot
            />
          )
        }
      />

      {/* Real authenticated workspace metadata cards (no synthetic/mock metrics) */}
      <section aria-label="Workspace summary" className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          title="Tenant Status"
          value={workspace?.tenant.status || "Unselected"}
          subtitle={workspace ? `Slug: ${workspace.tenant.slug}` : "Select an active tenant"}
          icon={<Building2 className="h-4 w-4" aria-hidden="true" />}
          badge={
            workspace
              ? {
                  label: workspace.tenant.currency_code,
                  tone: "info",
                }
              : undefined
          }
        />
        <KpiCard
          title="SaaS Plan"
          value={workspace?.subscription?.plan_name || "Unassigned"}
          subtitle={
            workspace?.subscription
              ? `Status: ${workspace.subscription.status}`
              : "No active commercial plan"
          }
          icon={<CreditCard className="h-4 w-4" aria-hidden="true" />}
        />
        <KpiCard
          title="Assigned Roles"
          value={activeMembership?.roles.length ?? 0}
          subtitle={activeMembership?.roles.join(", ") || "No roles in active tenant"}
          icon={<ShieldCheck className="h-4 w-4" aria-hidden="true" />}
        />
        <KpiCard
          title="Active Permissions"
          value={auth.permissions.length}
          subtitle={`Timezone: ${workspace?.tenant.timezone || "UTC"}`}
          icon={<Activity className="h-4 w-4" aria-hidden="true" />}
        />
      </section>

      {/* Tenant Memberships */}
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Tenant Workspaces
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Switch between authorized ISP tenants. Server-side session context updates immediately.
            </p>
          </div>
          <span className="text-xs font-medium text-slate-500">
            {auth.memberships.length} workspace{auth.memberships.length === 1 ? "" : "s"}
          </span>
        </div>

        {auth.memberships.length === 0 ? (
          <EmptyState
            className="mt-4"
            title="No tenant memberships"
            description="Your account is authenticated but has not been assigned to an active ISP workspace yet."
          />
        ) : (
          <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {auth.memberships.map((m) => {
              const isActive = m.tenant_id === auth.active_tenant_id;
              return (
                <button
                  key={m.membership_id}
                  type="button"
                  disabled={switchingTenant || isActive}
                  onClick={() => void switchTenant(m.tenant_id)}
                  className={`flex items-start justify-between rounded-xl border p-4 text-left transition-colors ${
                    isActive
                      ? "border-sky-600 bg-sky-50/70 ring-1 ring-sky-600/20"
                      : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
                  } disabled:cursor-default`}
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {m.tenant_name}
                    </p>
                    <p className="mt-0.5 truncate text-xs text-slate-500">
                      {m.roles.join(", ") || "No roles"}
                    </p>
                  </div>
                  <StatusBadge
                    label={isActive ? "Active" : m.status}
                    tone={isActive ? "info" : toneForStatus(m.status)}
                  />
                </button>
              );
            })}
          </div>
        )}
      </section>

      {/* Quick Module Directory */}
      <section className="grid gap-4 md:grid-cols-3">
        <Link
          href="/dashboard/network"
          className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition-colors hover:border-sky-300"
        >
          <Radio className="h-5 w-5 text-sky-600" aria-hidden="true" />
          <h3 className="mt-3 text-sm font-semibold text-slate-900 group-hover:text-sky-700">
            Network & Routers
          </h3>
          <p className="mt-1 text-xs text-slate-500">
            MikroTik RouterOS health monitoring, network sites, and FreeRADIUS sessions.
          </p>
        </Link>

        <Link
          href="/dashboard/customers"
          className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition-colors hover:border-sky-300"
        >
          <Users className="h-5 w-5 text-sky-600" aria-hidden="true" />
          <h3 className="mt-3 text-sm font-semibold text-slate-900 group-hover:text-sky-700">
            Customers & Packages
          </h3>
          <p className="mt-1 text-xs text-slate-500">
            Manage ISP subscribers, bandwidth profiles, internet plans, and voucher batches.
          </p>
        </Link>

        <Link
          href="/dashboard/operations"
          className="group rounded-xl border border-slate-200 bg-white p-5 shadow-xs transition-colors hover:border-sky-300"
        >
          <Activity className="h-5 w-5 text-sky-600" aria-hidden="true" />
          <h3 className="mt-3 text-sm font-semibold text-slate-900 group-hover:text-sky-700">
            Operations & Reconciliation
          </h3>
          <p className="mt-1 text-xs text-slate-500">
            Financial reconciliation runs, automated recovery operations, and worker health.
          </p>
        </Link>
      </section>
    </div>
  );
}
