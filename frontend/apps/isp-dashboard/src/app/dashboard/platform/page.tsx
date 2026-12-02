"use client";

import type { SaasPlan, TenantSummary, WorkerHeartbeat } from "@wiflow/types";
import { Plus, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  AlertBannerStrip,
  DataTable,
  PageHeader,
  PermissionGate,
  SearchFilterBar,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import {
  listPlatformTenants,
  listPlatformWorkers,
  listSaasPlans,
} from "@/lib/api/platform";

import {
  CreateSaasPlanModal,
  OnboardTenantModal,
  TenantStatusModal,
  TenantSubscriptionModal,
} from "./PlatformAdminModals";

type PlatformTab = "tenants" | "plans" | "workers";
const TENANT_PAGE_SIZE = 15;

export default function PlatformTenantsPage() {
  const { auth } = useAuth();
  const isPlatformAdmin = Boolean(auth?.user.is_platform_admin);

  const [activeTab, setActiveTab] = useState<PlatformTab>("tenants");
  const [tenants, setTenants] = useState<TenantSummary[]>([]);
  const [plans, setPlans] = useState<SaasPlan[]>([]);
  const [workers, setWorkers] = useState<WorkerHeartbeat[]>([]);
  const [loading, setLoading] = useState(isPlatformAdmin);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [tenantPage, setTenantPage] = useState(1);

  const [onboardOpen, setOnboardOpen] = useState(false);
  const [planOpen, setPlanOpen] = useState(false);
  const [statusTenant, setStatusTenant] = useState<TenantSummary | null>(null);
  const [subTenant, setSubTenant] = useState<TenantSummary | null>(null);

  const loadAll = useCallback(async () => {
    if (!isPlatformAdmin) return;
    setLoading(true);
    setError(null);
    const [tenantsRes, plansRes, workersRes] = await Promise.all([
      listPlatformTenants(),
      listSaasPlans().catch(() => null),
      listPlatformWorkers().catch(() => null),
    ]);
    setLoading(false);
    const errs: string[] = [];
    if (!tenantsRes.ok || !tenantsRes.data) {
      errs.push(tenantsRes.error || "Unable to load platform tenants.");
    } else {
      setTenants(tenantsRes.data);
    }
    if (plansRes?.ok && Array.isArray(plansRes.data)) {
      setPlans(plansRes.data);
    } else if (plansRes && !plansRes.ok && plansRes.error) {
      errs.push(plansRes.error);
    }
    if (workersRes?.ok && Array.isArray(workersRes.data)) {
      setWorkers(workersRes.data);
    } else if (workersRes && !workersRes.ok && workersRes.error) {
      errs.push(workersRes.error);
    }
    if (errs.length > 0) setError(errs.join(" · "));
  }, [isPlatformAdmin]);

  useEffect(() => {
    if (!isPlatformAdmin) {
      return;
    }
    let active = true;
    async function fetchInitial() {
      const [tenantsRes, plansRes, workersRes] = await Promise.all([
        listPlatformTenants(),
        listSaasPlans().catch(() => null),
        listPlatformWorkers().catch(() => null),
      ]);
      if (!active) return;
      setLoading(false);
      const errs: string[] = [];
      if (!tenantsRes.ok || !tenantsRes.data) {
        errs.push(tenantsRes.error || "Unable to load platform tenants.");
      } else {
        setTenants(tenantsRes.data);
      }
      if (plansRes?.ok && Array.isArray(plansRes.data)) {
        setPlans(plansRes.data);
      } else if (plansRes && !plansRes.ok && plansRes.error) {
        errs.push(plansRes.error);
      }
      if (workersRes?.ok && Array.isArray(workersRes.data)) {
        setWorkers(workersRes.data);
      } else if (workersRes && !workersRes.ok && workersRes.error) {
        errs.push(workersRes.error);
      }
      if (errs.length > 0) setError(errs.join(" · "));
    }
    void fetchInitial();
    return () => {
      active = false;
    };
  }, [isPlatformAdmin]);

  const filteredTenants = useMemo(() => {
    const q = search.trim().toLowerCase();
    return tenants.filter((t) => {
      if (statusFilter !== "ALL" && t.status !== statusFilter) return false;
      if (!q) return true;
      return (
        t.name.toLowerCase().includes(q) || t.slug.toLowerCase().includes(q)
      );
    });
  }, [tenants, search, statusFilter]);

  const tenantColumns: DataTableColumn<TenantSummary>[] = [
    {
      key: "tenant",
      header: "ISP Tenant",
      render: (t) => (
        <div>
          <p className="font-medium text-ink-primary">{t.name}</p>
          <p className="font-mono text-xs text-ink-muted">{t.slug}</p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (t) => (
        <StatusBadge label={t.status} tone={toneForStatus(t.status)} dot />
      ),
    },
    {
      key: "plan",
      header: "SaaS Plan",
      render: (t) =>
        t.subscription ? (
          <div className="flex items-center gap-2">
            <span className="font-medium text-ink-primary">
              {t.subscription.plan_name}
            </span>
            <StatusBadge
              label={t.subscription.status}
              tone={toneForStatus(t.subscription.status)}
            />
          </div>
        ) : (
          <span className="text-xs text-ink-muted">Unassigned</span>
        ),
    },
    {
      key: "region",
      header: "Currency / Timezone",
      render: (t) => (
        <span className="text-xs text-ink-secondary">
          {t.currency_code} · {t.timezone}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (t) => (
        <div className="flex items-center justify-end gap-1.5">
          <button
            type="button"
            onClick={() => setStatusTenant(t)}
            className="rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
          >
            Status
          </button>
          <button
            type="button"
            onClick={() => setSubTenant(t)}
            className="rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
          >
            Plan
          </button>
        </div>
      ),
    },
  ];

  const planColumns: DataTableColumn<SaasPlan>[] = [
    {
      key: "plan",
      header: "SaaS Plan",
      render: (p) => (
        <div>
          <p className="font-medium text-ink-primary">{p.name}</p>
          <p className="font-mono text-xs text-ink-muted">{p.code}</p>
        </div>
      ),
    },
    {
      key: "price",
      header: "Monthly Price",
      align: "right",
      render: (p) => (
        <span className="font-semibold text-ink-primary">
          {p.currency_code} {p.monthly_price}
        </span>
      ),
    },
    {
      key: "limits",
      header: "Limits (Routers / Sites / Subs)",
      render: (p) => (
        <span className="font-mono text-xs text-ink-secondary">
          {p.max_routers} / {p.max_sites} / {p.max_active_subscribers}
        </span>
      ),
    },
    {
      key: "active",
      header: "Status",
      render: (p) => (
        <StatusBadge
          label={p.is_active ? "ACTIVE" : "INACTIVE"}
          tone={p.is_active ? "success" : "neutral"}
          dot
        />
      ),
    },
  ];

  const workerColumns: DataTableColumn<WorkerHeartbeat>[] = [
    {
      key: "worker",
      header: "Worker",
      render: (w) => (
        <div>
          <p className="font-mono text-xs font-medium text-ink-primary">
            {w.worker_name}
          </p>
          <p className="text-[11px] text-ink-muted">
            {w.worker_type} · {w.hostname} (PID {w.pid})
          </p>
        </div>
      ),
    },
    {
      key: "liveness",
      header: "Liveness / Health",
      render: (w) => (
        <div className="flex items-center gap-1.5">
          <StatusBadge
            label={w.liveness_status}
            tone={w.liveness_status === "ALIVE" ? "success" : "warning"}
            dot
          />
          <StatusBadge
            label={w.execution_health}
            tone={toneForStatus(w.execution_health)}
          />
        </div>
      ),
    },
    {
      key: "task",
      header: "Current Task",
      render: (w) => (
        <span className="font-mono text-xs text-ink-secondary">
          {w.current_task || "Idle"}
        </span>
      ),
    },
    {
      key: "age",
      header: "Heartbeat Age",
      align: "right",
      render: (w) => (
        <span className="font-mono text-xs text-ink-secondary">
          {Math.round(w.heartbeat_age_seconds)}s
        </span>
      ),
    },
    {
      key: "failures",
      header: "Failures",
      align: "right",
      render: (w) => (
        <span className="font-mono text-xs text-ink-primary">
          {w.consecutive_failures}
        </span>
      ),
    },
  ];

  return (
    <PermissionGate platformAdminOnly showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Platform Administration"
          title="Platform Tenants, SaaS Plans & Workers"
          description="Onboard ISP tenants, manage tenant lifecycle and SaaS plans, and monitor platform background workers."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void loadAll()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-xs font-medium text-ink-primary hover:bg-surface-hover"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Refresh
              </button>
              {activeTab === "tenants" && (
                <button
                  type="button"
                  onClick={() => setOnboardOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-2 text-xs font-medium text-white hover:bg-brand-700"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  Onboard Tenant
                </button>
              )}
              {activeTab === "plans" && (
                <button
                  type="button"
                  onClick={() => setPlanOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-2 text-xs font-medium text-white hover:bg-brand-700"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  Create SaaS Plan
                </button>
              )}
            </div>
          }
        />

        {notice && (
          <AlertBannerStrip
            variant="success"
            title={notice}
            onDismiss={() => setNotice(null)}
          />
        )}

        <div
          role="tablist"
          aria-label="Platform administration sections"
          className="flex flex-wrap gap-2 border-b border-border-subtle"
        >
          {(
            [
              ["tenants", `ISP Tenants (${tenants.length})`],
              ["plans", `SaaS Plans (${plans.length})`],
              ["workers", `Background Workers (${workers.length})`],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeTab === key}
              onClick={() => setActiveTab(key)}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === key
                  ? "border-brand-600 text-brand-600 dark:border-brand-500 dark:text-brand-500"
                  : "border-transparent text-ink-secondary hover:text-ink-primary"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === "tenants" && (
          <div className="space-y-4">
            <SearchFilterBar
              searchValue={search}
              onSearchChange={(val) => {
                setSearch(val);
                setTenantPage(1);
              }}
              searchPlaceholder="Search tenants by name or slug..."
              filters={[
                {
                  id: "status",
                  label: "Filter by status",
                  value: statusFilter,
                  onChange: (val) => {
                    setStatusFilter(val);
                    setTenantPage(1);
                  },
                  options: [
                    { label: "All statuses", value: "ALL" },
                    { label: "Active", value: "ACTIVE" },
                    { label: "Pending", value: "PENDING" },
                    { label: "Suspended", value: "SUSPENDED" },
                    { label: "Closed", value: "CLOSED" },
                  ],
                },
              ]}
              hasActiveFilters={Boolean(search || statusFilter !== "ALL")}
              onReset={() => {
                setSearch("");
                setStatusFilter("ALL");
                setTenantPage(1);
              }}
            />

            <DataTable
              columns={tenantColumns}
              rows={filteredTenants.slice(
                (tenantPage - 1) * TENANT_PAGE_SIZE,
                tenantPage * TENANT_PAGE_SIZE
              )}
              rowKey={(t) => t.id}
              loading={isPlatformAdmin && loading}
              error={error}
              onRetry={() => void loadAll()}
              emptyTitle="No matching tenants"
              emptyDescription="No ISP tenants match your current search or filter criteria."
              pagination={{
                page: tenantPage,
                pageSize: TENANT_PAGE_SIZE,
                totalItems: filteredTenants.length,
                onPageChange: setTenantPage,
              }}
              caption="Platform ISP tenants"
            />
          </div>
        )}

        {activeTab === "plans" && (
          <DataTable
            columns={planColumns}
            rows={plans}
            rowKey={(p) => p.id}
            loading={isPlatformAdmin && loading}
            emptyTitle="No SaaS plans"
            emptyDescription="Create a SaaS plan before onboarding new ISP tenants."
            caption="Platform SaaS plans"
          />
        )}

        {activeTab === "workers" && (
          <DataTable
            columns={workerColumns}
            rows={workers}
            rowKey={(w) => w.id}
            loading={isPlatformAdmin && loading}
            emptyTitle="No worker heartbeats"
            emptyDescription="Background worker heartbeats will appear here when Celery workers are active."
            caption="Platform background workers"
          />
        )}

        <OnboardTenantModal
          open={onboardOpen}
          plans={plans}
          onClose={() => setOnboardOpen(false)}
          onOnboarded={(ws) => {
            setTenants((prev) => [ws.tenant, ...prev]);
            setNotice(`Onboarded ISP tenant "${ws.tenant.name}" (${ws.tenant.slug}).`);
          }}
        />

        <TenantStatusModal
          key={`status-${statusTenant?.id || "none"}`}
          tenant={statusTenant}
          onClose={() => setStatusTenant(null)}
          onUpdated={(updated) => {
            setTenants((prev) =>
              prev.map((item) => (item.id === updated.id ? updated : item))
            );
            setNotice(`Updated "${updated.name}" status to ${updated.status}.`);
          }}
        />

        <TenantSubscriptionModal
          key={`sub-${subTenant?.id || "none"}`}
          tenant={subTenant}
          plans={plans}
          onClose={() => setSubTenant(null)}
          onUpdated={(updated) => {
            setTenants((prev) =>
              prev.map((item) => (item.id === updated.id ? updated : item))
            );
            setNotice(`Updated SaaS subscription for "${updated.name}".`);
          }}
        />

        <CreateSaasPlanModal
          open={planOpen}
          onClose={() => setPlanOpen(false)}
          onCreated={(plan) => {
            setPlans((prev) => [...prev, plan]);
            setNotice(`Created SaaS plan "${plan.name}" (${plan.code}).`);
          }}
        />
      </div>
    </PermissionGate>
  );
}
