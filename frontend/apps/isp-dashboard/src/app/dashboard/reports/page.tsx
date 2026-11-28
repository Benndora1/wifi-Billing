"use client";

import { BarChart3 } from "lucide-react";

import {
  DataTable,
  PageHeader,
  PermissionGate,
  StatusBadge,
  type DataTableColumn,
} from "@/components/ui";

interface AnalyticsCapabilityRow {
  id: string;
  metric: string;
  source: string;
  status: "LIVE" | "NEEDS_AGGREGATION" | "DEFERRED_M11_7_6";
  notes: string;
}

const CAPABILITY_ROWS: AnalyticsCapabilityRow[] = [
  {
    id: "routers",
    metric: "Router Fleet Availability & Site Health",
    source: "GET /api/v1/ops/network/summary",
    status: "LIVE",
    notes: "Live on Executive Overview via SQL aggregation.",
  },
  {
    id: "sessions",
    metric: "Active Network Sessions & Stale Sessions",
    source: "GET /api/v1/ops/network/summary",
    status: "LIVE",
    notes: "Live on Executive Overview via SQL count.",
  },
  {
    id: "reconciliation",
    metric: "Pending Reconciliation Findings by Severity",
    source: "GET /api/v1/ops/reconciliation/summary",
    status: "LIVE",
    notes: "Live on Executive Overview via SQL aggregation.",
  },
  {
    id: "jobs",
    metric: "Provisioning Jobs & Recovery Health",
    source: "GET /api/v1/ops/jobs/summary, /ops/recovery/summary",
    status: "LIVE",
    notes: "Live on Executive Overview.",
  },
  {
    id: "subscribers",
    metric: "Total / Active / Suspended / Expired Subscribers",
    source: "Proposed: GET /api/v1/analytics/overview",
    status: "NEEDS_AGGREGATION",
    notes: "Not derived from unpaginated /subscriptions list to prevent inaccurate totals.",
  },
  {
    id: "revenue",
    metric: "M-Pesa Revenue Summaries & 30-Day Trends",
    source: "Proposed: GET /api/v1/analytics/overview",
    status: "NEEDS_AGGREGATION",
    notes: "Requires tenant-scoped SQL currency aggregation and daily time-series buckets.",
  },
  {
    id: "incidents",
    metric: "Active Operational Incidents & NOC Alerts",
    source: "Reserved for M11.7.6 HTTP APIs",
    status: "DEFERRED_M11_7_6",
    notes: "Backend M11.7.2–M11.7.5 services complete; HTTP endpoints deferred to M11.7.6/M12.8.",
  },
];

export default function ReportsPage() {
  const columns: DataTableColumn<AnalyticsCapabilityRow>[] = [
    {
      key: "metric",
      header: "Executive Metric",
      render: (row) => <span className="font-medium text-slate-900">{row.metric}</span>,
    },
    {
      key: "status",
      header: "Integration Status",
      render: (row) => (
        <StatusBadge
          label={
            row.status === "LIVE"
              ? "Live"
              : row.status === "NEEDS_AGGREGATION"
                ? "Needs Backend Aggregation"
                : "Deferred (M11.7.6)"
          }
          tone={
            row.status === "LIVE"
              ? "success"
              : row.status === "NEEDS_AGGREGATION"
                ? "warning"
                : "info"
          }
          dot
        />
      ),
    },
    {
      key: "source",
      header: "Backend Source",
      render: (row) => <span className="font-mono text-xs text-slate-600">{row.source}</span>,
    },
    {
      key: "notes",
      header: "Notes",
      render: (row) => <span className="text-xs text-slate-600">{row.notes}</span>,
    },
  ];

  return (
    <PermissionGate anyOf={["ops.read", "payments.read", "tenants.read"]} showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Analytics & Reporting"
          title="Reports & Backend Aggregation Readiness"
          description="Authoritative inventory of live executive metrics versus commercial aggregations requiring dedicated SQL endpoints."
          actions={
            <StatusBadge
              icon={<BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />}
              label="Zero Manufactured Metrics"
              tone="info"
            />
          }
        />

        <DataTable
          columns={columns}
          rows={CAPABILITY_ROWS}
          rowKey={(r) => r.id}
          caption="Executive analytics backend readiness matrix"
        />
      </div>
    </PermissionGate>
  );
}
