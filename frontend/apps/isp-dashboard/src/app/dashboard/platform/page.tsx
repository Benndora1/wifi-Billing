"use client";

import type { TenantSummary } from "@wiflow/types";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  DataTable,
  PageHeader,
  PermissionGate,
  SearchFilterBar,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { apiRequest } from "@/lib/api-client";

export default function PlatformTenantsPage() {
  const { auth } = useAuth();
  const isPlatformAdmin = Boolean(auth?.user.is_platform_admin);

  const [tenants, setTenants] = useState<TenantSummary[]>([]);
  const [loading, setLoading] = useState(isPlatformAdmin);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");

  const loadTenants = useCallback(async () => {
    if (!isPlatformAdmin) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    const res = await apiRequest<TenantSummary[]>("/api/v1/platform/tenants");
    setLoading(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to load platform tenants.");
      return;
    }
    setTenants(res.data);
  }, [isPlatformAdmin]);

  useEffect(() => {
    if (!isPlatformAdmin) {
      return;
    }
    let active = true;
    async function fetchInitial() {
      const res = await apiRequest<TenantSummary[]>("/api/v1/platform/tenants");
      if (!active) return;
      setLoading(false);
      if (!res.ok || !res.data) {
        setError(res.error || "Unable to load platform tenants.");
        return;
      }
      setTenants(res.data);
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
        t.name.toLowerCase().includes(q) ||
        t.slug.toLowerCase().includes(q)
      );
    });
  }, [tenants, search, statusFilter]);

  const columns: DataTableColumn<TenantSummary>[] = [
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
  ];

  return (
    <PermissionGate platformAdminOnly showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Platform Administration"
          title="Platform Tenants"
          description="Monitor onboarded ISP tenants and their SaaS plan subscriptions."
        />

        <SearchFilterBar
          searchValue={search}
          onSearchChange={setSearch}
          searchPlaceholder="Search tenants by name or slug..."
          filters={[
            {
              id: "status",
              label: "Filter by status",
              value: statusFilter,
              onChange: setStatusFilter,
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
          }}
        />

        <DataTable
          columns={columns}
          rows={filteredTenants}
          rowKey={(t) => t.id}
          loading={isPlatformAdmin && loading}
          error={error}
          onRetry={() => void loadTenants()}
          emptyTitle="No matching tenants"
          emptyDescription="No ISP tenants match your current search or filter criteria."
          caption="Platform ISP tenants"
        />
      </div>
    </PermissionGate>
  );
}
