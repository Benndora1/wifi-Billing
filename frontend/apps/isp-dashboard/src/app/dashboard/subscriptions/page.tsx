"use client";

import type {
  AccountingAnomaly,
  DisconnectAttempt,
  NetworkSession,
  ProvisioningJob,
  Subscription,
} from "@wiflow/types";
import { Play, RefreshCw, ShieldAlert } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  AlertBannerStrip,
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  Modal,
  PageHeader,
  PermissionGate,
  SearchFilterBar,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { listNetworkSessions } from "@/lib/api/network";
import {
  listAccountingAnomalies,
  listDisconnectAttempts,
  listProvisioningJobs,
  listSubscriptions,
  processSubscriptionOutbox,
  resolveAccountingAnomaly,
  retryProvisioningJob,
  suspendSubscription,
  sweepDueSubscriptions,
} from "@/lib/api/subscriptions";

type SubscriptionsTab = "subscriptions" | "jobs" | "disconnects" | "anomalies";
const SUB_PAGE_SIZE = 15;

function formatBytes(bytes: number | null): string {
  if (bytes === null) return "Unlimited";
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

export default function SubscriptionsPage() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("subscriptions.read");
  const canManage = hasPermission("subscriptions.manage");
  const canReadRouters = hasPermission("network.routers.read");

  const [mountNow] = useState(() => Date.now());
  const [activeTab, setActiveTab] = useState<SubscriptionsTab>("subscriptions");
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([]);
  const [sessions, setSessions] = useState<NetworkSession[]>([]);
  const [jobs, setJobs] = useState<ProvisioningJob[]>([]);
  const [disconnects, setDisconnects] = useState<DisconnectAttempt[]>([]);
  const [anomalies, setAnomalies] = useState<AccountingAnomaly[]>([]);
  const [loading, setLoading] = useState(canRead);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [subPage, setSubPage] = useState(1);

  // Authorized operational triggers (Process Outbox / Sweep Due)
  const [outboxConfirmOpen, setOutboxConfirmOpen] = useState(false);
  const [sweepConfirmOpen, setSweepConfirmOpen] = useState(false);
  const [runningTrigger, setRunningTrigger] = useState(false);

  // Suspend subscription flow (reason modal -> ConfirmDialog)
  const [subToSuspend, setSubToSuspend] = useState<Subscription | null>(null);
  const [suspendReason, setSuspendReason] = useState("");
  const [suspendConfirmOpen, setSuspendConfirmOpen] = useState(false);
  const [suspendError, setSuspendError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Retry provisioning job confirmation
  const [jobToRetry, setJobToRetry] = useState<ProvisioningJob | null>(null);
  const [retryingJob, setRetryingJob] = useState(false);

  // Resolve accounting anomaly modal
  const [anomalyToResolve, setAnomalyToResolve] = useState<AccountingAnomaly | null>(null);
  const [anomalyStatus, setAnomalyStatus] = useState<"RESOLVED" | "DISMISSED">("RESOLVED");
  const [anomalyNotes, setAnomalyNotes] = useState("");
  const [anomalyError, setAnomalyError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    if (!canRead) return;
    setLoading(true);
    setError(null);
    const [subRes, jobRes, discRes, anomRes, sessRes] = await Promise.all([
      listSubscriptions(),
      listProvisioningJobs(),
      listDisconnectAttempts(),
      listAccountingAnomalies(),
      canReadRouters ? listNetworkSessions(200).catch(() => null) : Promise.resolve(null),
    ]);
    setLoading(false);

    const errs: string[] = [];
    if (subRes.ok && subRes.data) setSubscriptions(subRes.data);
    else errs.push(subRes.error || "Unable to load subscriptions.");

    if (jobRes.ok && jobRes.data) setJobs(jobRes.data);
    else errs.push(jobRes.error || "Unable to load provisioning jobs.");

    if (discRes.ok && discRes.data) setDisconnects(discRes.data);
    else errs.push(discRes.error || "Unable to load disconnect attempts.");

    if (anomRes.ok && anomRes.data) setAnomalies(anomRes.data);
    else errs.push(anomRes.error || "Unable to load accounting anomalies.");

    if (sessRes?.ok && sessRes.data) setSessions(sessRes.data);

    if (errs.length > 0) setError(errs.join(" · "));
  }, [canRead, canReadRouters]);

  useEffect(() => {
    if (!canRead) return;
    let active = true;
    async function init() {
      const [subRes, jobRes, discRes, anomRes, sessRes] = await Promise.all([
        listSubscriptions(),
        listProvisioningJobs(),
        listDisconnectAttempts(),
        listAccountingAnomalies(),
        canReadRouters ? listNetworkSessions(200).catch(() => null) : Promise.resolve(null),
      ]);
      if (!active) return;
      setLoading(false);
      if (subRes.ok && subRes.data) setSubscriptions(subRes.data);
      if (jobRes.ok && jobRes.data) setJobs(jobRes.data);
      if (discRes.ok && discRes.data) setDisconnects(discRes.data);
      if (anomRes.ok && anomRes.data) setAnomalies(anomRes.data);
      if (sessRes?.ok && sessRes.data) setSessions(sessRes.data);
      const firstErr =
        (!subRes.ok && subRes.error) ||
        (!jobRes.ok && jobRes.error) ||
        (!discRes.ok && discRes.error) ||
        (!anomRes.ok && anomRes.error) ||
        null;
      if (firstErr) setError(firstErr);
    }
    void init();
    return () => {
      active = false;
    };
  }, [canRead, canReadRouters]);

  const activeSessionByAccountId = useMemo(() => {
    const map = new Map<string, NetworkSession>();
    for (const s of sessions) {
      if (s.network_account_id && s.status === "ACTIVE") {
        map.set(s.network_account_id, s);
      }
    }
    return map;
  }, [sessions]);

  async function handleProcessOutbox() {
    if (!canManage) return;
    setRunningTrigger(true);
    setError(null);
    const res = await processSubscriptionOutbox();
    setRunningTrigger(false);
    setOutboxConfirmOpen(false);
    if (!res.ok) {
      setError(res.error || "Unable to process subscription outbox.");
      return;
    }
    const summary = res.data
      ? Object.entries(res.data)
          .map(([k, v]) => `${k}: ${v}`)
          .join(", ")
      : "completed";
    setNotice(`Subscription outbox processed (${summary}).`);
    if (canRead) void loadAll();
  }

  async function handleSweepDue() {
    if (!canManage) return;
    setRunningTrigger(true);
    setError(null);
    const res = await sweepDueSubscriptions();
    setRunningTrigger(false);
    setSweepConfirmOpen(false);
    if (!res.ok) {
      setError(res.error || "Unable to sweep due subscriptions.");
      return;
    }
    const summary = res.data
      ? Object.entries(res.data)
          .map(([k, v]) => `${k}: ${v}`)
          .join(", ")
      : "completed";
    setNotice(`Due subscriptions sweep completed (${summary}).`);
    if (canRead) void loadAll();
  }

  const filteredSubs = useMemo(() => {
    const q = search.trim().toLowerCase();
    return subscriptions.filter((s) => {
      if (statusFilter !== "ALL" && s.status !== statusFilter) return false;
      if (!q) return true;
      return (
        s.id.toLowerCase().includes(q) ||
        s.customer_id.toLowerCase().includes(q) ||
        (s.status_reason || "").toLowerCase().includes(q)
      );
    });
  }, [subscriptions, search, statusFilter]);

  function handleRequestSuspendConfirm(event: React.FormEvent) {
    event.preventDefault();
    setSuspendError(null);
    if (suspendReason.trim().length < 3) {
      setSuspendError("A suspension reason of at least 3 characters is required.");
      return;
    }
    setSuspendConfirmOpen(true);
  }

  async function executeSuspend() {
    if (!subToSuspend) return;
    setSubmitting(true);
    const res = await suspendSubscription(subToSuspend.id, suspendReason.trim());
    setSubmitting(false);
    setSuspendConfirmOpen(false);
    if (!res.ok || !res.data) {
      setSuspendError(res.error || "Unable to suspend subscription.");
      return;
    }
    setSubToSuspend(null);
    setSuspendReason("");
    setNotice(`Subscription ${res.data.id.slice(0, 8)} suspended.`);
    await loadAll();
  }

  async function confirmRetryJob() {
    if (!jobToRetry) return;
    setRetryingJob(true);
    const res = await retryProvisioningJob(jobToRetry.id);
    setRetryingJob(false);
    setJobToRetry(null);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to retry provisioning job.");
      return;
    }
    setNotice(`Provisioning job ${res.data.id.slice(0, 8)} returned status ${res.data.status}.`);
    await loadAll();
  }

  async function handleResolveAnomaly(event: React.FormEvent) {
    event.preventDefault();
    if (!anomalyToResolve) return;
    setAnomalyError(null);
    if (anomalyNotes.trim().length < 3) {
      setAnomalyError("Resolution notes must be at least 3 characters.");
      return;
    }
    setSubmitting(true);
    const res = await resolveAccountingAnomaly(anomalyToResolve.id, {
      resolution_status: anomalyStatus,
      resolution_notes: anomalyNotes.trim(),
    });
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setAnomalyError(res.error || "Unable to resolve accounting anomaly.");
      return;
    }
    setAnomalyToResolve(null);
    setAnomalyNotes("");
    setNotice(`Accounting anomaly marked ${res.data.resolution_status}.`);
    await loadAll();
  }

  const subscriptionColumns: DataTableColumn<Subscription>[] = [
    {
      key: "id",
      header: "Subscription",
      render: (s) => (
        <div>
          <p className="font-mono text-xs font-medium text-slate-900">{s.id.slice(0, 8)}</p>
          <p className="font-mono text-[11px] text-slate-500">
            Cust: {s.customer_id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Lifecycle Status",
      render: (s) => <StatusBadge label={s.status} tone={toneForStatus(s.status)} dot />,
    },
    {
      key: "usage",
      header: "Data Usage",
      render: (s) => (
        <span className="text-xs text-slate-700">
          {formatBytes(s.data_used_bytes)} / {formatBytes(s.data_allowance_bytes)}
        </span>
      ),
    },
    {
      key: "window",
      header: "Expires / Remaining",
      render: (s) => {
        if (!s.expires_at) {
          return (
            <span className="text-xs text-ink-muted">{s.validity_start_policy}</span>
          );
        }
        const expMs = new Date(s.expires_at).getTime();
        const diffDays = Math.ceil((expMs - mountNow) / (24 * 60 * 60 * 1000));
        return (
          <div className="space-y-0.5">
            <p className="text-xs text-ink-secondary">
              {new Date(s.expires_at).toLocaleDateString()}
            </p>
            {s.status === "ACTIVE" && Number.isFinite(diffDays) ? (
              <StatusBadge
                label={
                  diffDays <= 0
                    ? "Expires today"
                    : `${diffDays}d left`
                }
                tone={diffDays <= 2 ? "danger" : diffDays <= 5 ? "warning" : "info"}
              />
            ) : null}
          </div>
        );
      },
    },
    {
      key: "network",
      header: "Session / IP",
      render: (s) => {
        if (!canReadRouters) {
          return <span className="text-xs text-ink-muted">—</span>;
        }
        const sess = activeSessionByAccountId.get(s.network_account_id);
        if (!sess) {
          return <StatusBadge label="Offline" tone="neutral" />;
        }
        return (
          <div>
            <StatusBadge label="Online" tone="success" dot />
            {sess.framed_ip_address && (
              <p className="mt-0.5 font-mono text-[11px] text-ink-muted">
                {sess.framed_ip_address}
              </p>
            )}
          </div>
        );
      },
    },
    {
      key: "reason",
      header: "Status Reason",
      render: (s) => (
        <span className="block max-w-[200px] truncate text-xs text-slate-500">
          {s.status_reason || "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (s) =>
        canManage && ["ACTIVE", "PENDING_ACTIVATION"].includes(s.status) ? (
          <button
            type="button"
            onClick={() => {
              setSuspendError(null);
              setSuspendReason("");
              setSubToSuspend(s);
            }}
            className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
          >
            Suspend
          </button>
        ) : null,
    },
  ];

  const jobColumns: DataTableColumn<ProvisioningJob>[] = [
    {
      key: "job",
      header: "Job",
      render: (j) => (
        <div>
          <p className="font-medium text-slate-900">{j.job_type}</p>
          <p className="font-mono text-xs text-slate-500">Sub: {j.subscription_id.slice(0, 8)}</p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Provisioning Status",
      render: (j) => <StatusBadge label={j.status} tone={toneForStatus(j.status)} dot />,
    },
    {
      key: "attempts",
      header: "Attempts",
      align: "center",
      render: (j) => (
        <span className="font-mono text-xs">
          {j.attempts}/{j.max_attempts}
        </span>
      ),
    },
    {
      key: "error",
      header: "Last Error",
      render: (j) => (
        <span className="block max-w-xs truncate text-xs text-slate-600">
          {j.last_error || "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (j) =>
        canManage && ["FAILED", "PARTIAL_RETRY", "PENDING"].includes(j.status) ? (
          <button
            type="button"
            onClick={() => setJobToRetry(j)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Retry
          </button>
        ) : null,
    },
  ];

  const disconnectColumns: DataTableColumn<DisconnectAttempt>[] = [
    {
      key: "session",
      header: "Session / IP",
      render: (d) => (
        <div>
          <p className="font-mono text-xs font-medium text-slate-900">{d.acct_session_id}</p>
          <p className="font-mono text-[11px] text-slate-500">{d.framed_ip_address || "—"}</p>
        </div>
      ),
    },
    {
      key: "outcome",
      header: "CoA Outcome",
      render: (d) => <StatusBadge label={d.outcome} tone={toneForStatus(d.outcome)} dot />,
    },
    {
      key: "latency",
      header: "Latency",
      align: "right",
      render: (d) => (
        <span className="font-mono text-xs">
          {d.latency_ms !== null ? `${d.latency_ms} ms` : "—"}
        </span>
      ),
    },
    {
      key: "created",
      header: "Attempted At",
      render: (d) => (
        <span className="text-xs text-slate-500">{new Date(d.created_at).toLocaleString()}</span>
      ),
    },
  ];

  const anomalyColumns: DataTableColumn<AccountingAnomaly>[] = [
    {
      key: "type",
      header: "Anomaly",
      render: (a) => (
        <div>
          <p className="font-medium text-slate-900">{a.anomaly_type}</p>
          <p className="font-mono text-xs text-slate-500">Router: {a.router_id.slice(0, 8)}</p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Resolution",
      render: (a) => (
        <StatusBadge
          label={a.resolution_status}
          tone={toneForStatus(a.resolution_status)}
          dot
        />
      ),
    },
    {
      key: "notes",
      header: "Notes",
      render: (a) => (
        <span className="block max-w-xs truncate text-xs text-slate-600">
          {a.resolution_notes || "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (a) =>
        canManage && a.resolution_status === "OPEN" ? (
          <button
            type="button"
            onClick={() => {
              setAnomalyError(null);
              setAnomalyNotes("");
              setAnomalyStatus("RESOLVED");
              setAnomalyToResolve(a);
            }}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Resolve
          </button>
        ) : null,
    },
  ];

  return (
    <PermissionGate anyOf={["subscriptions.read", "subscriptions.manage"]} showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Subscriber Lifecycle"
          title="Subscriptions & Provisioning"
          description="Monitor subscriber plans, RADIUS provisioning jobs, CoA disconnect attempts, and accounting anomalies."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              {canRead && (
                <button
                  type="button"
                  onClick={() => void loadAll()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-xs font-medium text-ink-primary hover:bg-surface-hover"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  Refresh
                </button>
              )}
              {canManage && (
                <>
                  <button
                    type="button"
                    onClick={() => setOutboxConfirmOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-xs font-medium text-ink-primary hover:bg-surface-hover"
                  >
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    Process Outbox
                  </button>
                  <button
                    type="button"
                    onClick={() => setSweepConfirmOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-2 text-xs font-medium text-white hover:bg-brand-700"
                  >
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                    Sweep Due
                  </button>
                </>
              )}
            </div>
          }
        />

        {error && <ErrorBanner message={error} onRetry={() => void loadAll()} />}
        {notice && (
          <AlertBannerStrip
            variant="success"
            title={notice}
            onDismiss={() => setNotice(null)}
          />
        )}

        <div
          role="tablist"
          aria-label="Subscription views"
          className="flex flex-wrap gap-2 border-b border-border-subtle"
        >
          {(
            [
              ["subscriptions", `Subscriptions (${subscriptions.length})`],
              ["jobs", `Provisioning Jobs (${jobs.length})`],
              ["disconnects", `Disconnect Attempts (${disconnects.length})`],
              ["anomalies", `Accounting Anomalies (${anomalies.length})`],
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
                  ? "border-sky-600 text-sky-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === "subscriptions" && (
          <div className="space-y-4">
            <SearchFilterBar
              searchValue={search}
              onSearchChange={(val) => {
                setSearch(val);
                setSubPage(1);
              }}
              searchPlaceholder="Search by subscription ID, customer ID, or reason..."
              filters={[
                {
                  id: "sub-status",
                  label: "Filter by status",
                  value: statusFilter,
                  onChange: (val) => {
                    setStatusFilter(val);
                    setSubPage(1);
                  },
                  options: [
                    { label: "All statuses", value: "ALL" },
                    { label: "Active", value: "ACTIVE" },
                    { label: "Pending Activation", value: "PENDING_ACTIVATION" },
                    { label: "Suspended", value: "SUSPENDED" },
                    { label: "Expired", value: "EXPIRED" },
                    { label: "Revoked", value: "REVOKED" },
                  ],
                },
              ]}
              hasActiveFilters={Boolean(search || statusFilter !== "ALL")}
              onReset={() => {
                setSearch("");
                setStatusFilter("ALL");
                setSubPage(1);
              }}
            />

            <DataTable
              columns={subscriptionColumns}
              rows={filteredSubs.slice(
                (subPage - 1) * SUB_PAGE_SIZE,
                subPage * SUB_PAGE_SIZE
              )}
              rowKey={(s) => s.id}
              loading={loading}
              emptyTitle="No subscriptions found"
              emptyDescription="Subscriptions are provisioned automatically upon payment settlement or voucher redemption."
              pagination={{
                page: subPage,
                pageSize: SUB_PAGE_SIZE,
                totalItems: filteredSubs.length,
                onPageChange: setSubPage,
              }}
              caption="Tenant subscriptions"
            />
          </div>
        )}

        {activeTab === "jobs" && (
          <DataTable
            columns={jobColumns}
            rows={jobs}
            rowKey={(j) => j.id}
            loading={loading}
            emptyTitle="No provisioning jobs"
            emptyDescription="RADIUS activation, suspension, and expiry jobs will appear here."
            caption="Provisioning jobs"
          />
        )}

        {activeTab === "disconnects" && (
          <DataTable
            columns={disconnectColumns}
            rows={disconnects}
            rowKey={(d) => d.id}
            loading={loading}
            emptyTitle="No disconnect attempts"
            emptyDescription="RADIUS CoA disconnect attempts will appear here when sessions are terminated."
            caption="RADIUS disconnect attempts"
          />
        )}

        {activeTab === "anomalies" && (
          <DataTable
            columns={anomalyColumns}
            rows={anomalies}
            rowKey={(a) => a.id}
            loading={loading}
            emptyTitle="No accounting anomalies"
            emptyDescription="No RADIUS accounting discrepancies have been detected."
            caption="Accounting anomalies"
          />
        )}

        {/* Suspend Subscription Modal */}
        <Modal
          open={subToSuspend !== null && !suspendConfirmOpen}
          title="Suspend Subscription"
          description="Suspending revokes active RADIUS access and initiates CoA session disconnect."
          onClose={() => setSubToSuspend(null)}
          disabled={submitting}
        >
          {suspendError && <ErrorBanner message={suspendError} className="mb-4" />}
          <form onSubmit={handleRequestSuspendConfirm} className="space-y-4">
            <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
              <p>
                Subscription <span className="font-mono font-semibold">{subToSuspend?.id}</span>{" "}
                will be suspended immediately.
              </p>
            </div>
            <div>
              <label htmlFor="suspend-reason" className="block text-sm font-medium text-slate-700">
                Suspension reason (required)
              </label>
              <textarea
                id="suspend-reason"
                rows={3}
                required
                minLength={3}
                value={suspendReason}
                onChange={(e) => setSuspendReason(e.target.value)}
                placeholder="e.g. Abuse report or manual account hold"
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setSubToSuspend(null)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-medium text-white hover:bg-rose-700"
              >
                Continue to confirmation
              </button>
            </div>
          </form>
        </Modal>

        <ConfirmDialog
          open={suspendConfirmOpen}
          title="Confirm subscription suspension?"
          description={`Suspend subscription ${subToSuspend?.id.slice(0, 8) || ""} with reason: "${suspendReason.trim()}". Active network sessions will be disconnected.`}
          confirmLabel="Suspend subscription"
          variant="danger"
          loading={submitting}
          onConfirm={() => void executeSuspend()}
          onCancel={() => setSuspendConfirmOpen(false)}
        />

        <ConfirmDialog
          open={jobToRetry !== null}
          title="Retry provisioning job?"
          description={`Re-execute ${jobToRetry?.job_type || "provisioning"} job ${jobToRetry?.id.slice(0, 8) || ""} now?`}
          confirmLabel="Retry job"
          variant="primary"
          loading={retryingJob}
          onConfirm={() => void confirmRetryJob()}
          onCancel={() => setJobToRetry(null)}
        />

        <Modal
          open={anomalyToResolve !== null}
          title="Resolve Accounting Anomaly"
          onClose={() => setAnomalyToResolve(null)}
          disabled={submitting}
        >
          {anomalyError && <ErrorBanner message={anomalyError} className="mb-4" />}
          <form onSubmit={handleResolveAnomaly} className="space-y-4">
            <div>
              <label htmlFor="anom-status" className="block text-sm font-medium text-slate-700">
                Resolution status
              </label>
              <select
                id="anom-status"
                value={anomalyStatus}
                onChange={(e) => setAnomalyStatus(e.target.value as "RESOLVED" | "DISMISSED")}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="RESOLVED">Resolved</option>
                <option value="DISMISSED">Dismissed</option>
              </select>
            </div>
            <div>
              <label htmlFor="anom-notes" className="block text-sm font-medium text-slate-700">
                Resolution notes (required)
              </label>
              <textarea
                id="anom-notes"
                rows={3}
                required
                minLength={3}
                value={anomalyNotes}
                onChange={(e) => setAnomalyNotes(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setAnomalyToResolve(null)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {submitting ? "Saving..." : "Save resolution"}
              </button>
            </div>
          </form>
        </Modal>

        <ConfirmDialog
          open={outboxConfirmOpen}
          title="Process subscription outbox?"
          description="This triggers pending transactional outbox events for this tenant to execute queued RADIUS provisioning actions."
          confirmLabel="Process Outbox"
          variant="primary"
          loading={runningTrigger}
          onConfirm={() => void handleProcessOutbox()}
          onCancel={() => setOutboxConfirmOpen(false)}
        />

        <ConfirmDialog
          open={sweepConfirmOpen}
          title="Sweep due subscriptions?"
          description="This evaluates expired or scheduled subscriptions for this tenant and enqueues due activation or expiry actions."
          confirmLabel="Sweep Due"
          variant="primary"
          loading={runningTrigger}
          onConfirm={() => void handleSweepDue()}
          onCancel={() => setSweepConfirmOpen(false)}
        />
      </div>
    </PermissionGate>
  );
}
