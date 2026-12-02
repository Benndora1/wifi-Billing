"use client";

import type {
  PaymentRefund,
  PesapalOperationsSummary,
  PesapalVerificationJob,
} from "@wiflow/types";
import { AlertTriangle, Clock, RefreshCw, RotateCcw, ShieldCheck } from "lucide-react";

import {
  AlertBannerStrip,
  DataTable,
  KpiCard,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";

export interface PesapalOpsPanelProps {
  summary: PesapalOperationsSummary | null;
  verificationJobs: PesapalVerificationJob[];
  reversals: PaymentRefund[];
  loading: boolean;
  jobStatusFilter: string;
  onJobStatusFilterChange: (status: string) => void;
  onRefresh: () => void;
}

const JOB_STATUS_OPTIONS = [
  "ALL",
  "PENDING",
  "RUNNING",
  "COMPLETED",
  "FAILED",
  "DEAD_LETTER",
] as const;

export function PesapalOpsPanel({
  summary,
  verificationJobs,
  reversals,
  loading,
  jobStatusFilter,
  onJobStatusFilterChange,
  onRefresh,
}: PesapalOpsPanelProps) {
  const counts = summary?.verification_jobs;
  const reconCounts = summary?.reconciliations;

  const activeJobs = (counts?.PENDING ?? 0) + (counts?.RUNNING ?? 0);
  const failedOrStale =
    (counts?.FAILED ?? 0) + (counts?.DEAD_LETTER ?? 0) + (counts?.stale_running ?? 0);
  const openRecons = (reconCounts?.OPEN ?? 0) + (reconCounts?.INVESTIGATING ?? 0);

  const jobColumns: DataTableColumn<PesapalVerificationJob>[] = [
    {
      key: "checkout",
      header: "Provider Checkout / Intent",
      render: (j) => (
        <div>
          <p className="font-mono text-xs font-medium text-ink-primary">
            {j.provider_checkout_id}
          </p>
          <p className="font-mono text-[11px] text-ink-muted">
            Intent: {j.payment_intent_id.slice(0, 12)}…
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Job Status",
      render: (j) => (
        <StatusBadge label={j.status} tone={toneForStatus(j.status)} dot />
      ),
    },
    {
      key: "providerStatus",
      header: "Last Provider Status",
      render: (j) =>
        j.last_provider_status ? (
          <StatusBadge
            label={j.last_provider_status}
            tone={toneForStatus(j.last_provider_status)}
          />
        ) : (
          <span className="text-xs text-ink-muted">Not queried yet</span>
        ),
    },
    {
      key: "attempts",
      header: "Attempts",
      render: (j) => (
        <span className="font-mono text-xs text-ink-secondary">
          {j.attempts} / {j.max_attempts}
        </span>
      ),
    },
    {
      key: "error",
      header: "Last Error / Lease",
      render: (j) =>
        j.last_error ? (
          <span className="block max-w-xs truncate text-xs text-[var(--wf-status-danger-fg)]">
            {j.last_error}
          </span>
        ) : j.claimed_by ? (
          <span className="font-mono text-[11px] text-ink-muted">
            Worker: {j.claimed_by}
          </span>
        ) : (
          <span className="text-xs text-ink-muted">—</span>
        ),
    },
    {
      key: "nextAttempt",
      header: "Next Attempt / Updated",
      render: (j) => (
        <span className="text-xs text-ink-muted">
          {new Date(j.completed_at || j.next_attempt_at).toLocaleString()}
        </span>
      ),
    },
  ];

  const reversalColumns: DataTableColumn<PaymentRefund>[] = [
    {
      key: "type",
      header: "Reversal Type",
      render: (r) => (
        <StatusBadge label={r.refund_type} tone={toneForStatus("REVERSED")} dot />
      ),
    },
    {
      key: "amount",
      header: "Amount",
      render: (r) => (
        <span className="font-semibold text-ink-primary">
          {r.currency_code} {r.amount}
        </span>
      ),
    },
    {
      key: "providerRef",
      header: "Provider Reference",
      render: (r) => (
        <span className="font-mono text-xs text-ink-secondary">
          {r.provider_reference || "—"}
        </span>
      ),
    },
    {
      key: "reason",
      header: "Reason",
      render: (r) => (
        <span className="block max-w-sm truncate text-xs text-ink-secondary">
          {r.reason}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => <StatusBadge label={r.status} tone={toneForStatus(r.status)} />,
    },
    {
      key: "created",
      header: "Recorded",
      render: (r) => (
        <span className="text-xs text-ink-muted">
          {new Date(r.created_at).toLocaleString()}
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      {/* Operational Guardrail Alerts */}
      {summary && !summary.production_approval_granted && (
        <AlertBannerStrip
          variant="info"
          title="Pesapal Production Approval Gate Active"
          description="Sandbox checkout and verification are available. Production checkout remains blocked until written Pesapal direct-merchant SaaS approval is granted."
        />
      )}

      {failedOrStale > 0 && (
        <AlertBannerStrip
          variant="warning"
          title={`${failedOrStale} Pesapal verification job(s) require attention`}
          description={`Failed: ${counts?.FAILED ?? 0} · Dead-letter: ${counts?.DEAD_LETTER ?? 0} · Stale running: ${counts?.stale_running ?? 0}. Inspect errors below or reconcile affected intents.`}
        />
      )}

      {/* KPI Cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          title="Verification Queue"
          value={activeJobs}
          subtitle={`Completed: ${counts?.COMPLETED ?? 0} · Schedule: ${
            summary?.verification_schedule_enabled ? "Enabled" : "Manual / Opt-in"
          }`}
          icon={<Clock className="h-4 w-4" aria-hidden="true" />}
          loading={loading && !summary}
        />
        <KpiCard
          title="Failed / Stale Jobs"
          value={failedOrStale}
          subtitle={`Dead-letter: ${counts?.DEAD_LETTER ?? 0} · Stale: ${counts?.stale_running ?? 0}`}
          badge={
            failedOrStale > 0
              ? { label: "Needs review", tone: "warning" }
              : { label: "Healthy", tone: "success" }
          }
          icon={<AlertTriangle className="h-4 w-4" aria-hidden="true" />}
          loading={loading && !summary}
        />
        <KpiCard
          title="Open Reconciliations"
          value={openRecons}
          subtitle={`Resolved: ${reconCounts?.RESOLVED ?? 0} · Disputed: ${reconCounts?.DISPUTED ?? 0}`}
          icon={<ShieldCheck className="h-4 w-4" aria-hidden="true" />}
          loading={loading && !summary}
        />
        <KpiCard
          title="Provider Reversals"
          value={summary?.provider_reversals_count ?? reversals.length}
          subtitle={
            summary?.last_reversal_at
              ? `Last: ${new Date(summary.last_reversal_at).toLocaleDateString()}`
              : "No provider reversals recorded"
          }
          badge={
            (summary?.provider_reversals_count ?? 0) > 0
              ? { label: "Exception", tone: "danger" }
              : undefined
          }
          icon={<RotateCcw className="h-4 w-4" aria-hidden="true" />}
          loading={loading && !summary}
        />
      </div>

      {/* Verification Jobs Section */}
      <section className="space-y-3" aria-label="Pesapal verification jobs">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-ink-primary">
              Authoritative Verification Jobs
            </h2>
            <p className="text-xs text-ink-muted">
              Asynchronous server-side GetTransactionStatus verification queue. Browser returns never confirm payments.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <label htmlFor="pesapal-job-status-filter" className="sr-only">
              Filter verification jobs by status
            </label>
            <select
              id="pesapal-job-status-filter"
              aria-label="Filter verification jobs by status"
              value={jobStatusFilter}
              onChange={(e) => onJobStatusFilterChange(e.target.value)}
              className="rounded-lg border border-border-strong bg-surface-card px-3 py-1.5 text-xs text-ink-primary focus:border-brand-500 focus:outline-none focus:ring-1 focus:ring-brand-500"
            >
              {JOB_STATUS_OPTIONS.map((opt) => (
                <option key={opt} value={opt}>
                  {opt === "ALL" ? "All job statuses" : opt}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={onRefresh}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1.5 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              Refresh
            </button>
          </div>
        </div>

        <DataTable
          columns={jobColumns}
          rows={verificationJobs}
          rowKey={(j) => j.id}
          loading={loading}
          emptyTitle="No Pesapal verification jobs"
          emptyDescription="Authoritative verification jobs will appear here when Pesapal IPNs or status checks are queued."
          caption="Pesapal verification jobs"
        />
      </section>

      {/* Provider Reversals Section */}
      <section className="space-y-3" aria-label="Pesapal provider reversals">
        <div>
          <h2 className="text-sm font-semibold text-ink-primary">
            Provider Reversals &amp; Chargeback Exceptions
          </h2>
          <p className="text-xs text-ink-muted">
            Append-only provider reversal ledger entries isolated from original settled payments.
          </p>
        </div>

        <DataTable
          columns={reversalColumns}
          rows={reversals}
          rowKey={(r) => r.id}
          loading={loading}
          emptyTitle="No provider reversals"
          emptyDescription="No Pesapal provider reversals or chargebacks have been recorded for this tenant."
          caption="Pesapal provider reversals"
        />
      </section>
    </div>
  );
}
