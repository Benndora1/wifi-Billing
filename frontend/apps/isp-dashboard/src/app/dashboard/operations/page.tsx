"use client";

import type {
  QueueChannelMetrics,
  ReconciliationFinding,
  ReconciliationRun,
  ReconciliationSummary,
  RecoveryEvent,
  RecoveryOperation,
  RecoverySummary,
  RecoverySweepResult,
  StuckJobItem,
  StuckJobsReport,
  TenantQueuesReport,
} from "@wiflow/types";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import {
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  KpiCard,
  Modal,
  PageHeader,
  PermissionGate,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import {
  approveDeadLetterJobReplay,
  approveFailedOutboxReplay,
  cancelRecoveryOperation,
  getReconciliationSummary,
  getRecoverySummary,
  getTenantQueues,
  listReconciliationFindings,
  listReconciliationRuns,
  listRecoveryEvents,
  listRecoveryOperations,
  listStuckJobs,
  reviewReconciliationFinding,
  triggerReconciliationRun,
  triggerRecoverySweep,
} from "@/lib/api/operations";

type OpsTab = "findings" | "runs" | "recovery" | "approvals" | "queues";

const PAGE_SIZE = 25;

export default function OperationsPage() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("ops.read");
  const canReconcile = hasPermission("ops.reconcile");
  const canRecover = hasPermission("ops.recover");
  const canApproveReplay = hasPermission("ops.recover.approve");

  const [activeTab, setActiveTab] = useState<OpsTab>("findings");

  // Summaries & lists
  const [reconSummary, setReconSummary] = useState<ReconciliationSummary | null>(null);
  const [recoverySummary, setRecoverySummary] = useState<RecoverySummary | null>(null);
  const [findings, setFindings] = useState<ReconciliationFinding[]>([]);
  const [runs, setRuns] = useState<ReconciliationRun[]>([]);
  const [operations, setOperations] = useState<RecoveryOperation[]>([]);
  const [stuckReport, setStuckReport] = useState<StuckJobsReport | null>(null);
  const [queuesReport, setQueuesReport] = useState<TenantQueuesReport | null>(null);
  const [queuesLoading, setQueuesLoading] = useState(false);
  const [queuesError, setQueuesError] = useState<string | null>(null);

  const [loading, setLoading] = useState(canRead);
  const [error, setError] = useState<string | null>(null);
  const [policyNotice, setPolicyNotice] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Server-side filters & offset stepping (never fabricating total counts)
  const [findingStatus, setFindingStatus] = useState("OPEN");
  const [findingSeverity, setFindingSeverity] = useState("ALL");
  const [findingClassification, setFindingClassification] = useState("ALL");
  const [findingOffset, setFindingOffset] = useState(0);

  const [opStatusFilter, setOpStatusFilter] = useState("ALL");
  const [opOffset, setOpOffset] = useState(0);

  // Finding detail & review modal
  const [selectedFinding, setSelectedFinding] = useState<ReconciliationFinding | null>(null);
  const [reviewStatus, setReviewStatus] = useState<
    "OPEN" | "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED"
  >("ACKNOWLEDGED");
  const [reviewNotes, setReviewNotes] = useState("");
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);

  // Reconciliation run confirmation
  const [runConfirmOpen, setRunConfirmOpen] = useState(false);
  const [runningRecon, setRunningRecon] = useState(false);

  // Bounded recovery sweep confirmation (max_operations <= 25)
  const [sweepConfirmOpen, setSweepConfirmOpen] = useState(false);
  const [sweeping, setSweeping] = useState(false);
  const [sweepResult, setSweepResult] = useState<RecoverySweepResult | null>(null);

  // Recovery operation events modal (monotonic seq ref guards against rapid clicks)
  const [selectedOp, setSelectedOp] = useState<RecoveryOperation | null>(null);
  const [opEvents, setOpEvents] = useState<RecoveryEvent[]>([]);
  const [opEventsLoading, setOpEventsLoading] = useState(false);
  const [opEventsError, setOpEventsError] = useState<string | null>(null);
  const opEventsSeqRef = useRef(0);

  // Cancel recovery operation (reason -> ConfirmDialog)
  const [opToCancel, setOpToCancel] = useState<RecoveryOperation | null>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [cancelConfirmOpen, setCancelConfirmOpen] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);

  // Manual replay approval (ops.recover.approve only; reason -> ConfirmDialog)
  const [itemToReplay, setItemToReplay] = useState<StuckJobItem | null>(null);
  const [replayReason, setReplayReason] = useState("");
  const [replayExecuteNow, setReplayExecuteNow] = useState(true);
  const [replayConfirmOpen, setReplayConfirmOpen] = useState(false);
  const [replayError, setReplayError] = useState<string | null>(null);
  const [replaying, setReplaying] = useState(false);

  const loadAll = useCallback(async () => {
    if (!canRead) return;
    setLoading(true);
    setError(null);

    const [rSumRes, recSumRes, fRes, runsRes, opsRes, stuckRes] = await Promise.all([
      getReconciliationSummary(),
      getRecoverySummary(),
      listReconciliationFindings({
        resolution_status: findingStatus !== "ALL" ? findingStatus : undefined,
        severity: findingSeverity !== "ALL" ? findingSeverity : undefined,
        classification: findingClassification !== "ALL" ? findingClassification : undefined,
        limit: PAGE_SIZE,
        offset: findingOffset,
      }),
      listReconciliationRuns({ limit: PAGE_SIZE, offset: 0 }),
      listRecoveryOperations({
        status: opStatusFilter !== "ALL" ? opStatusFilter : undefined,
        limit: PAGE_SIZE,
        offset: opOffset,
      }),
      listStuckJobs(),
    ]);

    setLoading(false);
    const errs: string[] = [];

    if (rSumRes.ok && rSumRes.data) setReconSummary(rSumRes.data);
    else errs.push(rSumRes.error || "Unable to load reconciliation summary.");

    if (recSumRes.ok && recSumRes.data) setRecoverySummary(recSumRes.data);
    else errs.push(recSumRes.error || "Unable to load recovery summary.");

    if (fRes.ok && fRes.data) setFindings(fRes.data);
    else errs.push(fRes.error || "Unable to load reconciliation findings.");

    if (runsRes.ok && runsRes.data) setRuns(runsRes.data);
    else errs.push(runsRes.error || "Unable to load reconciliation runs.");

    if (opsRes.ok && opsRes.data) setOperations(opsRes.data);
    else errs.push(opsRes.error || "Unable to load recovery operations.");

    if (stuckRes.ok && stuckRes.data) setStuckReport(stuckRes.data);
    else errs.push(stuckRes.error || "Unable to load stuck jobs.");

    if (activeTab === "queues" && typeof getTenantQueues === "function") {
      setQueuesLoading(true);
      setQueuesError(null);
      const qRes = await getTenantQueues();
      setQueuesLoading(false);
      if (qRes.ok && qRes.data) setQueuesReport(qRes.data);
      else setQueuesError(qRes.error || "Unable to load queue health metrics.");
    }

    if (errs.length > 0) setError(errs.join(" · "));
  }, [
    activeTab,
    canRead,
    findingStatus,
    findingSeverity,
    findingClassification,
    findingOffset,
    opStatusFilter,
    opOffset,
  ]);

  useEffect(() => {
    if (!canRead) return;
    let active = true;
    async function init() {
      const [rSumRes, recSumRes, fRes, runsRes, opsRes, stuckRes] = await Promise.all([
        getReconciliationSummary(),
        getRecoverySummary(),
        listReconciliationFindings({
          resolution_status: findingStatus !== "ALL" ? findingStatus : undefined,
          severity: findingSeverity !== "ALL" ? findingSeverity : undefined,
          classification: findingClassification !== "ALL" ? findingClassification : undefined,
          limit: PAGE_SIZE,
          offset: findingOffset,
        }),
        listReconciliationRuns({ limit: PAGE_SIZE, offset: 0 }),
        listRecoveryOperations({
          status: opStatusFilter !== "ALL" ? opStatusFilter : undefined,
          limit: PAGE_SIZE,
          offset: opOffset,
        }),
        listStuckJobs(),
      ]);
      if (!active) return;
      setLoading(false);
      if (rSumRes.ok && rSumRes.data) setReconSummary(rSumRes.data);
      if (recSumRes.ok && recSumRes.data) setRecoverySummary(recSumRes.data);
      if (fRes.ok && fRes.data) setFindings(fRes.data);
      if (runsRes.ok && runsRes.data) setRuns(runsRes.data);
      if (opsRes.ok && opsRes.data) setOperations(opsRes.data);
      if (stuckRes.ok && stuckRes.data) setStuckReport(stuckRes.data);
      const firstErr =
        (!rSumRes.ok && rSumRes.error) ||
        (!recSumRes.ok && recSumRes.error) ||
        (!fRes.ok && fRes.error) ||
        (!runsRes.ok && runsRes.error) ||
        (!opsRes.ok && opsRes.error) ||
        (!stuckRes.ok && stuckRes.error) ||
        null;
      if (firstErr) setError(firstErr);
    }
    void init();
    return () => {
      active = false;
    };
  }, [
    canRead,
    findingStatus,
    findingSeverity,
    findingClassification,
    findingOffset,
    opStatusFilter,
    opOffset,
  ]);

  useEffect(() => {
    if (!canRead || activeTab !== "queues" || typeof getTenantQueues !== "function") return;
    let active = true;
    async function loadQueues() {
      const res = await getTenantQueues();
      if (!active) return;
      setQueuesLoading(false);
      if (res.ok && res.data) {
        setQueuesError(null);
        setQueuesReport(res.data);
      } else {
        setQueuesError(res.error || "Unable to load queue health metrics.");
      }
    }
    void loadQueues();
    return () => {
      active = false;
    };
  }, [canRead, activeTab]);

  async function executeReconciliationRun() {
    if (runningRecon) return;
    setRunningRecon(true);
    setRunConfirmOpen(false);
    setError(null);
    setPolicyNotice(null);
    setNotice(null);

    const res = await triggerReconciliationRun({ batch_size: 200 });
    setRunningRecon(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Conflict (${res.errorCode || "409"}): ${res.error || "A reconciliation run is already in progress."}`
        );
      } else {
        setError(res.error || "Unable to trigger reconciliation run.");
      }
      return;
    }

    setNotice(
      `Reconciliation run ${res.data.id.slice(0, 8)} finished with status ${res.data.status} (${res.data.records_inspected} inspected, ${res.data.findings_created} created).`
    );
    await loadAll();
  }

  async function handleReviewFinding(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedFinding) return;
    setReviewSubmitting(true);
    setReviewError(null);

    const res = await reviewReconciliationFinding(selectedFinding.id, {
      resolution_status: reviewStatus,
      resolution_notes: reviewNotes.trim() || null,
    });
    setReviewSubmitting(false);

    if (!res.ok || !res.data) {
      setReviewError(res.error || "Unable to update finding review status.");
      return;
    }

    setSelectedFinding(null);
    setReviewNotes("");
    setNotice(`Finding ${res.data.rule_code} marked ${res.data.resolution_status}.`);
    await loadAll();
  }

  async function executeRecoverySweep() {
    if (sweeping) return;
    setSweeping(true);
    setSweepConfirmOpen(false);
    setError(null);
    setPolicyNotice(null);

    const res = await triggerRecoverySweep(25);
    setSweeping(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Recovery conflict (${res.errorCode || "409"}): ${res.error || "Sweep rejected by policy."}`
        );
      } else {
        setError(res.error || "Bounded recovery sweep failed.");
      }
      return;
    }

    setSweepResult(res.data);
    await loadAll();
  }

  async function openOperationEvents(op: RecoveryOperation) {
    const seq = ++opEventsSeqRef.current;
    setSelectedOp(op);
    setOpEventsLoading(true);
    setOpEventsError(null);
    setOpEvents([]);

    const res = await listRecoveryEvents({ operation_id: op.id, limit: 100, offset: 0 });
    if (seq !== opEventsSeqRef.current) return;
    setOpEventsLoading(false);

    if (!res.ok || !res.data) {
      setOpEventsError(res.error || "Unable to load recovery audit events.");
      return;
    }
    setOpEvents(res.data);
  }

  function handleRequestCancelConfirm(event: React.FormEvent) {
    event.preventDefault();
    setCancelError(null);
    if (cancelReason.trim().length < 3) {
      setCancelError("Cancellation reason must be at least 3 characters.");
      return;
    }
    setCancelConfirmOpen(true);
  }

  async function executeCancelOp() {
    if (!opToCancel || cancelling) return;
    setCancelling(true);
    setCancelConfirmOpen(false);
    setCancelError(null);

    const res = await cancelRecoveryOperation(opToCancel.id, cancelReason.trim());
    setCancelling(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Cancellation rejected (${res.errorCode || "409"}): ${res.error || "Operation cannot be cancelled in its current state."}`
        );
        setOpToCancel(null);
      } else {
        setCancelError(res.error || "Unable to cancel recovery operation.");
      }
      return;
    }

    setOpToCancel(null);
    setCancelReason("");
    setNotice(`Recovery operation ${res.data.id.slice(0, 8)} status is now ${res.data.status}.`);
    await loadAll();
  }

  function handleRequestReplayConfirm(event: React.FormEvent) {
    event.preventDefault();
    setReplayError(null);
    if (replayReason.trim().length < 3) {
      setReplayError("Approval reason must be at least 3 characters.");
      return;
    }
    setReplayConfirmOpen(true);
  }

  async function executeManualReplay() {
    if (!itemToReplay || replaying) return;
    setReplaying(true);
    setReplayConfirmOpen(false);
    setReplayError(null);
    setPolicyNotice(null);

    const payload = { reason: replayReason.trim(), execute_now: replayExecuteNow };
    const res =
      itemToReplay.resource_type === "provisioning_job"
        ? await approveDeadLetterJobReplay(itemToReplay.resource_id, payload)
        : await approveFailedOutboxReplay(itemToReplay.resource_id, payload);
    setReplaying(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Replay policy rejected (${res.errorCode || "409"}): ${res.error || "Item is not eligible for replay."}`
        );
        setItemToReplay(null);
      } else {
        setReplayError(res.error || "Manual replay approval failed.");
      }
      return;
    }

    setItemToReplay(null);
    setReplayReason("");
    setNotice(
      `Replay operation ${res.data.id.slice(0, 8)} recorded with status ${res.data.status}${
        res.data.last_error ? ` (${res.data.last_error})` : ""
      }.`
    );
    await loadAll();
  }

  const findingColumns: DataTableColumn<ReconciliationFinding>[] = [
    {
      key: "rule",
      header: "Finding / Rule",
      render: (f) => (
        <div className="max-w-xs">
          <p className="truncate font-medium text-slate-900">{f.summary}</p>
          <p className="font-mono text-xs text-slate-500">
            {f.rule_code} · {f.resource_type}
          </p>
        </div>
      ),
    },
    {
      key: "severity",
      header: "Severity",
      render: (f) => <StatusBadge label={f.severity} tone={toneForStatus(f.severity)} />,
    },
    {
      key: "classification",
      header: "Classification",
      render: (f) => <span className="text-xs text-slate-600">{f.classification}</span>,
    },
    {
      key: "status",
      header: "Review Status",
      render: (f) => (
        <StatusBadge
          label={f.resolution_status}
          tone={toneForStatus(f.resolution_status)}
          dot
        />
      ),
    },
    {
      key: "actions",
      header: "Details",
      align: "right",
      render: (f) => (
        <button
          type="button"
          onClick={() => {
            setReviewError(null);
            setReviewStatus(
              f.resolution_status === "OPEN" ? "ACKNOWLEDGED" : f.resolution_status
            );
            setReviewNotes(f.resolution_notes || "");
            setSelectedFinding(f);
          }}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Inspect
        </button>
      ),
    },
  ];

  const runColumns: DataTableColumn<ReconciliationRun>[] = [
    {
      key: "run",
      header: "Run",
      render: (r) => (
        <div>
          <p className="font-mono text-xs font-medium text-slate-900">{r.id.slice(0, 8)}</p>
          <p className="text-xs text-slate-500">{r.trigger_source}</p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => <StatusBadge label={r.status} tone={toneForStatus(r.status)} dot />,
    },
    {
      key: "inspected",
      header: "Inspected / Findings",
      render: (r) => (
        <span className="text-xs text-slate-700">
          {r.records_inspected} inspected · +{r.findings_created} created / {r.findings_reopened}{" "}
          reopened
        </span>
      ),
    },
    {
      key: "started",
      header: "Started",
      render: (r) => (
        <span className="text-xs text-slate-500">{new Date(r.started_at).toLocaleString()}</span>
      ),
    },
  ];

  const operationColumns: DataTableColumn<RecoveryOperation>[] = [
    {
      key: "op",
      header: "Action / Target",
      render: (o) => (
        <div>
          <p className="font-medium text-slate-900">{o.action_type}</p>
          <p className="font-mono text-xs text-slate-500">
            {o.target_resource_type}: {o.target_resource_id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (o) => <StatusBadge label={o.status} tone={toneForStatus(o.status)} dot />,
    },
    {
      key: "attempts",
      header: "Attempts",
      align: "center",
      render: (o) => (
        <span className="font-mono text-xs">
          {o.attempts}/{o.max_attempts}
        </span>
      ),
    },
    {
      key: "trigger",
      header: "Trigger",
      render: (o) => <span className="text-xs text-slate-600">{o.trigger_source}</span>,
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (o) => (
        <div className="flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={() => void openOperationEvents(o)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Events
          </button>
          {canRecover && ["PENDING", "FAILED"].includes(o.status) && (
            <button
              type="button"
              onClick={() => {
                setCancelError(null);
                setCancelReason("");
                setOpToCancel(o);
              }}
              className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
            >
              Cancel
            </button>
          )}
        </div>
      ),
    },
  ];

  const stuckColumns: DataTableColumn<StuckJobItem>[] = [
    {
      key: "item",
      header: "Resource / Type",
      render: (i) => (
        <div>
          <p className="font-medium text-slate-900">{i.job_type}</p>
          <p className="font-mono text-xs text-slate-500">
            {i.resource_type}: {i.resource_id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (i) => <StatusBadge label={i.status} tone={toneForStatus(i.status)} dot />,
    },
    {
      key: "reason",
      header: "Reason / Last Error",
      render: (i) => (
        <span className="block max-w-xs truncate text-xs text-slate-600">
          {i.last_error || i.reason}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Manual Approval",
      align: "right",
      render: (i) => {
        const eligible =
          (i.resource_type === "provisioning_job" && i.status === "DEAD_LETTER") ||
          (i.resource_type === "outbox_event" && i.status === "FAILED");
        if (!canApproveReplay || !eligible) return null;
        return (
          <button
            type="button"
            onClick={() => {
              setReplayError(null);
              setReplayReason("");
              setReplayExecuteNow(true);
              setItemToReplay(i);
            }}
            className="rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100"
          >
            Approve & Replay
          </button>
        );
      },
    },
  ];

  const queueColumns: DataTableColumn<QueueChannelMetrics>[] = [
    {
      key: "queue_name",
      header: "Queue Channel",
      render: (q) => (
        <span className="font-mono text-xs font-semibold text-foreground">{q.queue_name}</span>
      ),
    },
    {
      key: "pending",
      header: "Pending",
      align: "center",
      render: (q) => (
        <StatusBadge
          label={String(q.pending)}
          tone={q.pending > 20 ? "warning" : "neutral"}
        />
      ),
    },
    {
      key: "processing",
      header: "Processing",
      align: "center",
      render: (q) => <span className="font-mono text-xs text-foreground">{q.processing}</span>,
    },
    {
      key: "failed",
      header: "Failed",
      align: "center",
      render: (q) => (
        <StatusBadge
          label={String(q.failed)}
          tone={q.failed > 0 ? "danger" : "success"}
        />
      ),
    },
    {
      key: "dead_letter",
      header: "Dead-Letter",
      align: "center",
      render: (q) => (
        <StatusBadge
          label={String(q.dead_letter)}
          tone={q.dead_letter > 0 ? "danger" : "neutral"}
        />
      ),
    },
    {
      key: "oldest_age",
      header: "Oldest Pending",
      align: "right",
      render: (q) => (
        <span className="font-mono text-xs text-muted-foreground">
          {q.oldest_pending_age_seconds !== null ? `${Math.round(q.oldest_pending_age_seconds)}s` : "—"}
        </span>
      ),
    },
    {
      key: "retries_latency",
      header: "Retries / Avg Latency",
      align: "right",
      render: (q) => (
        <span className="font-mono text-xs text-muted-foreground">
          {q.total_retries} retries ·{" "}
          {q.avg_latency_ms !== null ? `${Math.round(q.avg_latency_ms)} ms` : "—"}
        </span>
      ),
    },
  ];

  const highCritCount =
    (reconSummary?.open_by_severity.CRITICAL ?? 0) + (reconSummary?.open_by_severity.HIGH ?? 0);

  return (
    <PermissionGate
      anyOf={["ops.read", "ops.reconcile", "ops.recover", "ops.recover.approve"]}
      showForbidden
    >
      <div className="space-y-6">
        <PageHeader
          eyebrow="Reliability & Integrity"
          title="Reconciliation & Recovery Operations"
          description="Read-only financial/subscription discrepancy detection, bounded automatic recovery sweeps, and explicit manual replay approvals."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              {canRead && (
                <button
                  type="button"
                  onClick={() => void loadAll()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                  Refresh
                </button>
              )}
              {canReconcile && (
                <button
                  type="button"
                  disabled={runningRecon}
                  onClick={() => setRunConfirmOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                >
                  <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  {runningRecon ? "Running..." : "Run Reconciliation"}
                </button>
              )}
              {canRecover && (
                <button
                  type="button"
                  disabled={sweeping}
                  onClick={() => setSweepConfirmOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  {sweeping ? "Sweeping..." : "Run Recovery Sweep"}
                </button>
              )}
            </div>
          }
        />

        {error && <ErrorBanner message={error} onRetry={canRead ? () => void loadAll() : undefined} />}

        {policyNotice && (
          <div
            role="alert"
            className="flex items-start justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900"
          >
            <div className="flex items-start gap-2">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
              <p>{policyNotice}</p>
            </div>
            <button
              type="button"
              onClick={() => setPolicyNotice(null)}
              className="text-xs font-medium text-amber-800 hover:underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {notice && (
          <div
            role="status"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
          >
            {notice}
          </div>
        )}

        {recoverySummary?.circuit_breaker_open && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-900"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" aria-hidden="true" />
            <p>
              <strong>Recovery circuit breaker is OPEN</strong> for this tenant. Automatic recovery
              execution is paused until failure rates subside.
            </p>
          </div>
        )}

        {sweepResult && (
          <section
            role="status"
            className="rounded-xl border border-sky-200 bg-sky-50/70 p-4 text-xs text-slate-800"
          >
            <div className="flex items-center justify-between">
              <p className="font-semibold text-slate-900">Bounded Recovery Sweep Outcome</p>
              <button
                type="button"
                onClick={() => setSweepResult(null)}
                className="text-xs font-medium text-sky-700 hover:underline"
              >
                Dismiss
              </button>
            </div>
            <p className="mt-1 font-mono text-[11px] text-slate-700">
              Execution: {JSON.stringify(sweepResult.execution)} · Supersession:{" "}
              {JSON.stringify(sweepResult.supersession)}
            </p>
          </section>
        )}

        {/* KPI Strip */}
        {canRead && (
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              title="Open Findings"
              value={reconSummary ? reconSummary.open_findings : "—"}
              subtitle={
                reconSummary
                  ? `${highCritCount} high/critical · ${reconSummary.total_findings} total`
                  : undefined
              }
              icon={<AlertTriangle className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
            <KpiCard
              title="Latest Recon Run"
              value={reconSummary?.latest_run?.status || "None"}
              subtitle={
                reconSummary?.latest_run
                  ? `${reconSummary.latest_run.records_inspected} records inspected`
                  : "No runs recorded"
              }
              icon={<CheckCircle2 className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
            <KpiCard
              title="Recovery Operations"
              value={recoverySummary ? recoverySummary.total_operations : "—"}
              badge={
                recoverySummary
                  ? {
                      label: recoverySummary.circuit_breaker_open ? "Circuit Open" : "Nominal",
                      tone: recoverySummary.circuit_breaker_open ? "danger" : "success",
                    }
                  : undefined
              }
              icon={<Activity className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
            <KpiCard
              title="Stuck / Dead-Letter"
              value={stuckReport ? stuckReport.items.length : "—"}
              subtitle="Candidates requiring operator review"
              icon={<ShieldAlert className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
          </section>
        )}

        {/* Tabs */}
        {canRead && (
          <>
            <div role="tablist" aria-label="Operations sections" className="flex flex-wrap gap-2 border-b border-slate-200">
              {(
                [
                  ["findings", `Reconciliation Findings (${findings.length})`],
                  ["runs", `Reconciliation Runs (${runs.length})`],
                  ["recovery", `Recovery Operations (${operations.length})`],
                  ["approvals", `Manual Replay Approvals (${stuckReport?.items.length ?? 0})`],
                  [
                    "queues",
                    queuesReport ? `Queue Health (${queuesReport.queues.length})` : "Queue Health",
                  ],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === key}
                  onClick={() => {
                    if (key === "queues" && activeTab !== "queues") {
                      setQueuesLoading(true);
                      setQueuesError(null);
                    }
                    setActiveTab(key);
                  }}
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

            {activeTab === "findings" && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
                  <select
                    aria-label="Filter findings by status"
                    value={findingStatus}
                    onChange={(e) => {
                      setFindingStatus(e.target.value);
                      setFindingOffset(0);
                    }}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                  >
                    <option value="ALL">All statuses</option>
                    <option value="OPEN">Open</option>
                    <option value="ACKNOWLEDGED">Acknowledged</option>
                    <option value="RESOLVED">Resolved</option>
                    <option value="DISMISSED">Dismissed</option>
                  </select>
                  <select
                    aria-label="Filter findings by severity"
                    value={findingSeverity}
                    onChange={(e) => {
                      setFindingSeverity(e.target.value);
                      setFindingOffset(0);
                    }}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                  >
                    <option value="ALL">All severities</option>
                    <option value="CRITICAL">Critical</option>
                    <option value="HIGH">High</option>
                    <option value="MEDIUM">Medium</option>
                    <option value="LOW">Low</option>
                  </select>
                  <select
                    aria-label="Filter findings by classification"
                    value={findingClassification}
                    onChange={(e) => {
                      setFindingClassification(e.target.value);
                      setFindingOffset(0);
                    }}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                  >
                    <option value="ALL">All classifications</option>
                    <option value="DETERMINISTIC">Deterministic</option>
                    <option value="POTENTIAL">Potential</option>
                    <option value="REQUIRES_MANUAL_REVIEW">Manual Review</option>
                    <option value="INFORMATIONAL">Informational</option>
                  </select>
                </div>

                <DataTable
                  columns={findingColumns}
                  rows={findings}
                  rowKey={(f) => f.id}
                  loading={loading}
                  emptyTitle="No reconciliation findings"
                  emptyDescription="No discrepancies match the selected filters."
                  caption="Reconciliation findings"
                />

                {(findingOffset > 0 || findings.length === PAGE_SIZE) && (
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      disabled={findingOffset === 0}
                      onClick={() => setFindingOffset((o) => Math.max(0, o - PAGE_SIZE))}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-50"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={findings.length < PAGE_SIZE}
                      onClick={() => setFindingOffset((o) => o + PAGE_SIZE)}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-50"
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                )}
              </div>
            )}

            {activeTab === "runs" && (
              <DataTable
                columns={runColumns}
                rows={runs}
                rowKey={(r) => r.id}
                loading={loading}
                emptyTitle="No reconciliation runs"
                emptyDescription="Trigger a read-only reconciliation run to inspect payment, refund, subscription, and provisioning integrity."
                caption="Reconciliation runs"
              />
            )}

            {activeTab === "recovery" && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
                  <select
                    aria-label="Filter recovery operations by status"
                    value={opStatusFilter}
                    onChange={(e) => {
                      setOpStatusFilter(e.target.value);
                      setOpOffset(0);
                    }}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                  >
                    <option value="ALL">All statuses</option>
                    <option value="PENDING">Pending</option>
                    <option value="RUNNING">Running</option>
                    <option value="SUCCEEDED">Succeeded</option>
                    <option value="FAILED">Failed</option>
                    <option value="CANCELLED">Cancelled</option>
                    <option value="SUPERSEDED">Superseded</option>
                  </select>
                </div>

                <DataTable
                  columns={operationColumns}
                  rows={operations}
                  rowKey={(o) => o.id}
                  loading={loading}
                  emptyTitle="No recovery operations"
                  emptyDescription="Bounded automatic recovery and manually approved replay operations appear here."
                  caption="Recovery operations"
                />

                {(opOffset > 0 || operations.length === PAGE_SIZE) && (
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      disabled={opOffset === 0}
                      onClick={() => setOpOffset((o) => Math.max(0, o - PAGE_SIZE))}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-50"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={operations.length < PAGE_SIZE}
                      onClick={() => setOpOffset((o) => o + PAGE_SIZE)}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-50"
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  </div>
                )}
              </div>
            )}

            {activeTab === "approvals" && (
              <div className="space-y-4">
                <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
                  Manual replay of <code className="font-mono">DEAD_LETTER</code> provisioning jobs
                  and <code className="font-mono">FAILED</code> outbox events is strictly separated
                  from automatic recovery and requires the{" "}
                  <code className="font-mono">ops.recover.approve</code> permission.
                </div>
                <DataTable
                  columns={stuckColumns}
                  rows={stuckReport?.items || []}
                  rowKey={(i) => `${i.resource_type}:${i.resource_id}`}
                  loading={loading}
                  emptyTitle="No stuck or dead-letter items"
                  emptyDescription="No provisioning jobs or outbox events currently require manual replay review."
                  caption="Stuck and dead-letter replay candidates"
                />
              </div>
            )}

            {activeTab === "queues" && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-muted/40 px-4 py-3 text-xs text-muted-foreground">
                  <p>
                    Tenant-scoped processing queue depth, retry pressure, and dead-letter backlog
                    across all background channels.
                  </p>
                  {queuesReport?.evaluated_at && (
                    <span className="font-mono text-[11px]">
                      Evaluated {new Date(queuesReport.evaluated_at).toLocaleString()}
                    </span>
                  )}
                </div>
                {queuesError && (
                  <ErrorBanner message={queuesError} onRetry={() => void loadAll()} />
                )}
                <DataTable
                  columns={queueColumns}
                  rows={queuesReport?.queues || []}
                  rowKey={(q) => q.queue_name}
                  loading={queuesLoading}
                  emptyTitle="No queue metrics available"
                  emptyDescription="Queue depth telemetry will appear once the tenant queue snapshot is returned."
                  caption="Tenant processing queue health"
                />
              </div>
            )}
          </>
        )}

        {/* Reconciliation Run Confirmation */}
        <ConfirmDialog
          open={runConfirmOpen}
          title="Run tenant reconciliation?"
          description="Executes a read-only reconciliation scan (batch size 200) across payments, refunds, subscriptions, and provisioning without modifying any financial records."
          confirmLabel="Start reconciliation"
          variant="primary"
          loading={runningRecon}
          onConfirm={() => void executeReconciliationRun()}
          onCancel={() => setRunConfirmOpen(false)}
        />

        {/* Bounded Recovery Sweep Confirmation */}
        <ConfirmDialog
          open={sweepConfirmOpen}
          title="Run bounded automatic recovery sweep?"
          description="Detects and executes up to 25 eligible automatic recovery operations. Manual-approval dead-letter items are never replayed automatically."
          confirmLabel="Run recovery sweep"
          variant="primary"
          loading={sweeping}
          onConfirm={() => void executeRecoverySweep()}
          onCancel={() => setSweepConfirmOpen(false)}
        />

        {/* Finding Detail & Review Modal */}
        <Modal
          open={selectedFinding !== null}
          title={selectedFinding?.rule_code || "Finding details"}
          description="Updating finding review state records operator triage notes and never mutates financial or subscription records."
          onClose={() => setSelectedFinding(null)}
          maxWidthClass="max-w-2xl"
        >
          {selectedFinding && (
            <div className="space-y-4">
              {reviewError && <ErrorBanner message={reviewError} />}
              <div className="rounded-lg border border-border-subtle bg-surface-subtle p-4 text-xs">
                <p className="font-medium text-ink-primary">{selectedFinding.summary}</p>
                <p className="mt-2 font-mono text-ink-secondary">
                  Expected: {selectedFinding.expected_value ?? "—"} · Actual:{" "}
                  {selectedFinding.actual_value ?? "—"}{" "}
                  {selectedFinding.currency_code ? `(${selectedFinding.currency_code})` : ""}
                </p>
                <p className="mt-1 font-mono text-ink-muted">
                  Resource: {selectedFinding.resource_type} / {selectedFinding.resource_id}
                </p>
              </div>

              {canReconcile && (
                <form onSubmit={handleReviewFinding} className="space-y-3">
                  <div>
                    <label htmlFor="rev-status" className="block text-xs font-medium text-ink-secondary">
                      Review status
                    </label>
                    <select
                      id="rev-status"
                      value={reviewStatus}
                      onChange={(e) =>
                        setReviewStatus(
                          e.target.value as "OPEN" | "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED"
                        )
                      }
                      className="mt-1 block w-full rounded-lg border border-border-strong bg-surface-card px-3 py-1.5 text-sm text-ink-primary"
                    >
                      <option value="ACKNOWLEDGED">Acknowledged</option>
                      <option value="RESOLVED">Resolved</option>
                      <option value="DISMISSED">Dismissed</option>
                      <option value="OPEN">Reopen (Open)</option>
                    </select>
                  </div>
                  <div>
                    <label htmlFor="rev-notes" className="block text-xs font-medium text-ink-secondary">
                      Review notes (optional)
                    </label>
                    <textarea
                      id="rev-notes"
                      rows={3}
                      value={reviewNotes}
                      onChange={(e) => setReviewNotes(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
                    />
                  </div>
                  <div className="flex justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setSelectedFinding(null)}
                      className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={reviewSubmitting}
                      className="rounded-lg bg-brand-600 px-4 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
                    >
                      {reviewSubmitting ? "Saving..." : "Save review"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}
        </Modal>

        {/* Recovery Operation Events Modal */}
        <Modal
          open={selectedOp !== null}
          title={`Recovery Audit Events — ${selectedOp?.action_type || ""}`}
          description={selectedOp ? `Operation ${selectedOp.id} · Status: ${selectedOp.status}` : undefined}
          onClose={() => setSelectedOp(null)}
          maxWidthClass="max-w-2xl"
        >
          {opEventsError && <ErrorBanner message={opEventsError} className="mb-3" />}
          {opEventsLoading ? (
            <p className="py-4 text-xs text-ink-muted">Loading append-only recovery events...</p>
          ) : opEvents.length === 0 ? (
            <p className="py-4 text-xs text-ink-muted">No recovery events recorded for this operation.</p>
          ) : (
            <div className="max-h-80 divide-y divide-border-subtle overflow-y-auto rounded-lg border border-border-subtle text-xs">
              {opEvents.map((ev) => (
                <div key={ev.id} className="p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink-primary">{ev.event_type}</span>
                    <span className="text-ink-muted">
                      {new Date(ev.created_at).toLocaleString()}
                    </span>
                  </div>
                  <p className="mt-0.5 text-ink-secondary">
                    {ev.status_before || "—"} → {ev.status_after || "—"} · Actor: {ev.actor_type}
                  </p>
                  {ev.error_message && (
                    <p className="mt-1 font-mono text-rose-600 dark:text-rose-400">{ev.error_message}</p>
                  )}
                </div>
              ))}
            </div>
          )}
        </Modal>

        {/* Cancel Recovery Operation Modal -> ConfirmDialog */}
        <Modal
          open={opToCancel !== null && !cancelConfirmOpen}
          title="Cancel Recovery Operation"
          onClose={() => setOpToCancel(null)}
          disabled={cancelling}
        >
          {cancelError && <ErrorBanner message={cancelError} className="mb-3" />}
          <form onSubmit={handleRequestCancelConfirm} className="space-y-4">
            <div>
              <label htmlFor="cancel-reason" className="block text-sm font-medium text-ink-secondary">
                Cancellation reason (required, min 3 chars)
              </label>
              <textarea
                id="cancel-reason"
                rows={3}
                required
                minLength={3}
                value={cancelReason}
                onChange={(e) => setCancelReason(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setOpToCancel(null)}
                className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-hover"
              >
                Back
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
          open={cancelConfirmOpen}
          title="Confirm operation cancellation?"
          description={`Cancel recovery operation ${opToCancel?.id.slice(0, 8) || ""} (${opToCancel?.action_type || ""}) with reason: "${cancelReason.trim()}"?`}
          confirmLabel="Cancel operation"
          variant="danger"
          loading={cancelling}
          onConfirm={() => void executeCancelOp()}
          onCancel={() => setCancelConfirmOpen(false)}
        />

        {/* Manual Replay Approval Modal -> ConfirmDialog */}
        <Modal
          open={itemToReplay !== null && !replayConfirmOpen}
          title="Approve Manual Replay"
          description={`Resource: ${itemToReplay?.resource_type || ""} (${itemToReplay?.resource_id || ""})`}
          onClose={() => setItemToReplay(null)}
          disabled={replaying}
        >
          {replayError && <ErrorBanner message={replayError} className="mb-3" />}
          <form onSubmit={handleRequestReplayConfirm} className="space-y-4">
            <div>
              <label htmlFor="replay-reason" className="block text-sm font-medium text-ink-secondary">
                Approval reason (required, min 3 chars)
              </label>
              <textarea
                id="replay-reason"
                rows={3}
                required
                minLength={3}
                value={replayReason}
                onChange={(e) => setReplayReason(e.target.value)}
                placeholder="Verified root cause resolved; safe to replay"
                className="mt-1 block w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>
            <label className="inline-flex items-center gap-2 text-xs text-ink-secondary">
              <input
                type="checkbox"
                checked={replayExecuteNow}
                onChange={(e) => setReplayExecuteNow(e.target.checked)}
              />
              Execute replay immediately upon approval
            </label>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setItemToReplay(null)}
                className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-sm font-medium text-ink-secondary hover:bg-surface-hover"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700"
              >
                Continue to confirmation
              </button>
            </div>
          </form>
        </Modal>

        <ConfirmDialog
          open={replayConfirmOpen}
          title="Approve & replay dead-letter/failed item?"
          description={`Approve manual replay of ${itemToReplay?.resource_type || ""} ${itemToReplay?.resource_id.slice(0, 8) || ""} with reason: "${replayReason.trim()}"?`}
          confirmLabel="Approve & replay"
          variant="danger"
          loading={replaying}
          onConfirm={() => void executeManualReplay()}
          onCancel={() => setReplayConfirmOpen(false)}
        />
      </div>
    </PermissionGate>
  );
}
