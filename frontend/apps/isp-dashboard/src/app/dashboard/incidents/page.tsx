"use client";

import type {
  AlertChannel,
  AlertChannelType,
  IncidentEvent,
  IncidentNotification,
  IncidentSeverity,
  IncidentStatus,
  IncidentSubsystem,
  OperationalIncident,
  ScopedIncidentSuppressResult,
} from "@wiflow/types";
import {
  AlertOctagon,
  Bell,
  BellOff,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Plus,
  RefreshCw,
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
  acknowledgeIncident,
  addIncidentComment,
  closeIncident,
  createAlertChannel,
  investigateIncident,
  listAlertChannels,
  listInAppInbox,
  listIncidentEvents,
  listIncidentNotifications,
  listIncidents,
  markInAppNotificationRead,
  reopenIncident,
  resolveIncident,
  suppressIncident,
  suppressScopedIncidents,
  unsuppressIncident,
  updateAlertChannel,
} from "@/lib/api/incidents";

type NocTab = "incidents" | "suppression" | "channels" | "inbox";
type GuardedAction = "suppress" | "unsuppress" | "resolve" | "reopen" | "close";

const PAGE_SIZE = 25;

const SUBSYSTEMS: IncidentSubsystem[] = [
  "HEALTH",
  "WORKER",
  "QUEUE",
  "NETWORK",
  "RADIUS",
  "RECONCILIATION",
  "RECOVERY",
];

const SEVERITIES: IncidentSeverity[] = ["LOW", "MEDIUM", "HIGH", "CRITICAL"];
const CHANNEL_TYPES: AlertChannelType[] = ["IN_APP", "WEBHOOK", "EMAIL", "SMS"];

// Mirrors backend incident_service.ALLOWED_LIFECYCLE_TRANSITIONS
const ALLOWED_TRANSITIONS: Record<IncidentStatus, readonly IncidentStatus[]> = {
  OPEN: ["ACKNOWLEDGED", "INVESTIGATING", "SUPPRESSED", "RESOLVED"],
  ACKNOWLEDGED: ["INVESTIGATING", "SUPPRESSED", "RESOLVED"],
  INVESTIGATING: ["SUPPRESSED", "RESOLVED"],
  SUPPRESSED: ["OPEN", "RESOLVED"],
  RESOLVED: ["OPEN", "CLOSED"],
  CLOSED: [],
};

function formatMutationError(
  status: number,
  error: string | null | undefined,
  fallback: string
): string {
  if (status === 0) {
    return "Request timed out or lost connection before confirmation. Refresh and verify current state before retrying.";
  }
  return error || fallback;
}

function defaultSuppressUntilLocal(): string {
  const dt = new Date(Date.now() + 2 * 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(
    dt.getHours()
  )}:${pad(dt.getMinutes())}`;
}

export default function IncidentsPage() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("ops.read");
  const canManageIncidents = hasPermission("ops.incidents.manage");
  const canManageAlerts = hasPermission("ops.alerts.manage");

  const [activeTab, setActiveTab] = useState<NocTab>(
    canRead ? "incidents" : canManageIncidents ? "suppression" : "channels"
  );

  // Shared monotonic fetch sequence guard (prevents M12.7 L4 refresh/filter races)
  const fetchSeqRef = useRef(0);
  const timelineSeqRef = useRef(0);

  // Loaded data
  const [incidents, setIncidents] = useState<OperationalIncident[]>([]);
  const [channels, setChannels] = useState<AlertChannel[]>([]);
  const [inbox, setInbox] = useState<IncidentNotification[]>([]);
  const [deliveries, setDeliveries] = useState<IncidentNotification[]>([]);

  const [loading, setLoading] = useState(canRead);
  const [error, setError] = useState<string | null>(null);
  const [policyNotice, setPolicyNotice] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Server-side filters & offset stepping (never fabricating total counts)
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [severityFilter, setSeverityFilter] = useState("ALL");
  const [subsystemFilter, setSubsystemFilter] = useState("ALL");
  const [incidentOffset, setIncidentOffset] = useState(0);

  const [inboxUnreadOnly, setInboxUnreadOnly] = useState(true);
  const [inboxOffset, setInboxOffset] = useState(0);
  const [deliveryStatusFilter, setDeliveryStatusFilter] = useState("ALL");

  // Incident detail & append-only timeline modal
  const [selectedIncident, setSelectedIncident] = useState<OperationalIncident | null>(null);
  const [timeline, setTimeline] = useState<IncidentEvent[]>([]);
  const [timelineLoading, setTimelineLoading] = useState(false);
  const [timelineError, setTimelineError] = useState<string | null>(null);
  const [commentText, setCommentText] = useState("");
  const [commentSubmitting, setCommentSubmitting] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);

  // Guarded lifecycle action modal -> ConfirmDialog
  const [pendingAction, setPendingAction] = useState<GuardedAction | null>(null);
  const [actionReason, setActionReason] = useState("");
  const [actionSuppressUntil, setActionSuppressUntil] = useState(defaultSuppressUntilLocal);
  const [actionFormError, setActionFormError] = useState<string | null>(null);
  const [actionConfirmOpen, setActionConfirmOpen] = useState(false);

  // Scoped maintenance suppression tab
  const [scopedSubsystem, setScopedSubsystem] = useState<IncidentSubsystem>("NETWORK");
  const [scopedResourceType, setScopedResourceType] = useState("");
  const [scopedResourceId, setScopedResourceId] = useState("");
  const [scopedUntil, setScopedUntil] = useState(defaultSuppressUntilLocal);
  const [scopedMaxItems, setScopedMaxItems] = useState("100");
  const [scopedReason, setScopedReason] = useState("");
  const [scopedError, setScopedError] = useState<string | null>(null);
  const [scopedConfirmOpen, setScopedConfirmOpen] = useState(false);
  const [scopedSubmitting, setScopedSubmitting] = useState(false);
  const [scopedResult, setScopedResult] = useState<ScopedIncidentSuppressResult | null>(null);

  // Alert channel create/edit modal (write-only secret, wiped immediately on submit/close)
  const [channelModalOpen, setChannelModalOpen] = useState(false);
  const [editingChannel, setEditingChannel] = useState<AlertChannel | null>(null);
  const [chName, setChName] = useState("");
  const [chType, setChType] = useState<AlertChannelType>("IN_APP");
  const [chMinSeverity, setChMinSeverity] = useState<IncidentSeverity>("MEDIUM");
  const [chWebhookUrl, setChWebhookUrl] = useState("");
  const [chEmailRecipients, setChEmailRecipients] = useState("");
  const [chSecret, setChSecret] = useState("");
  const [chEnabled, setChEnabled] = useState(true);
  const [chFormError, setChFormError] = useState<string | null>(null);
  const [chSubmitting, setChSubmitting] = useState(false);
  const [chConfirmOpen, setChConfirmOpen] = useState(false);
  const [markingReadId, setMarkingReadId] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    if (!canRead) return;
    const seq = ++fetchSeqRef.current;
    setLoading(true);
    setError(null);

    const [incRes, chRes, inboxRes, delRes] = await Promise.all([
      listIncidents({
        status: statusFilter !== "ALL" ? statusFilter : undefined,
        severity: severityFilter !== "ALL" ? severityFilter : undefined,
        source_subsystem: subsystemFilter !== "ALL" ? subsystemFilter : undefined,
        limit: PAGE_SIZE,
        offset: incidentOffset,
      }),
      listAlertChannels(),
      listInAppInbox({
        unread_only: inboxUnreadOnly,
        limit: PAGE_SIZE,
        offset: inboxOffset,
      }),
      listIncidentNotifications({
        status: deliveryStatusFilter !== "ALL" ? deliveryStatusFilter : undefined,
        limit: 50,
        offset: 0,
      }),
    ]);

    if (seq !== fetchSeqRef.current) return;
    setLoading(false);

    const errs: string[] = [];
    if (incRes.ok && incRes.data) setIncidents(incRes.data);
    else errs.push(incRes.error || "Unable to load incidents.");

    if (chRes.ok && chRes.data) setChannels(chRes.data);
    else errs.push(chRes.error || "Unable to load alert channels.");

    if (inboxRes.ok && inboxRes.data) setInbox(inboxRes.data);
    else errs.push(inboxRes.error || "Unable to load NOC inbox.");

    if (delRes.ok && delRes.data) setDeliveries(delRes.data);
    else errs.push(delRes.error || "Unable to load notification deliveries.");

    if (errs.length > 0) setError(errs.join(" · "));
  }, [
    canRead,
    statusFilter,
    severityFilter,
    subsystemFilter,
    incidentOffset,
    inboxUnreadOnly,
    inboxOffset,
    deliveryStatusFilter,
  ]);

  useEffect(() => {
    if (!canRead) return;
    const seq = ++fetchSeqRef.current;
    async function init() {
      const [incRes, chRes, inboxRes, delRes] = await Promise.all([
        listIncidents({
          status: statusFilter !== "ALL" ? statusFilter : undefined,
          severity: severityFilter !== "ALL" ? severityFilter : undefined,
          source_subsystem: subsystemFilter !== "ALL" ? subsystemFilter : undefined,
          limit: PAGE_SIZE,
          offset: incidentOffset,
        }),
        listAlertChannels(),
        listInAppInbox({
          unread_only: inboxUnreadOnly,
          limit: PAGE_SIZE,
          offset: inboxOffset,
        }),
        listIncidentNotifications({
          status: deliveryStatusFilter !== "ALL" ? deliveryStatusFilter : undefined,
          limit: 50,
          offset: 0,
        }),
      ]);
      if (seq !== fetchSeqRef.current) return;
      setLoading(false);
      if (incRes.ok && incRes.data) setIncidents(incRes.data);
      if (chRes.ok && chRes.data) setChannels(chRes.data);
      if (inboxRes.ok && inboxRes.data) setInbox(inboxRes.data);
      if (delRes.ok && delRes.data) setDeliveries(delRes.data);
      const firstErr =
        (!incRes.ok && incRes.error) ||
        (!chRes.ok && chRes.error) ||
        (!inboxRes.ok && inboxRes.error) ||
        (!delRes.ok && delRes.error) ||
        null;
      if (firstErr) setError(firstErr);
    }
    void init();
  }, [
    canRead,
    statusFilter,
    severityFilter,
    subsystemFilter,
    incidentOffset,
    inboxUnreadOnly,
    inboxOffset,
    deliveryStatusFilter,
  ]);

  async function openIncidentDetail(inc: OperationalIncident) {
    const seq = ++timelineSeqRef.current;
    setSelectedIncident(inc);
    setTimeline([]);
    setTimelineError(null);
    setCommentText("");
    setTimelineLoading(true);

    const res = await listIncidentEvents(inc.id, { limit: 100, offset: 0 });
    if (seq !== timelineSeqRef.current) return;
    setTimelineLoading(false);

    if (!res.ok || !res.data) {
      setTimelineError(res.error || "Unable to load incident timeline.");
      return;
    }
    setTimeline(res.data);
  }

  async function handleQuickTransition(kind: "acknowledge" | "investigate") {
    if (!selectedIncident || actionBusy) return;
    setActionBusy(true);
    setPolicyNotice(null);
    setNotice(null);
    setTimelineError(null);

    const res =
      kind === "acknowledge"
        ? await acknowledgeIncident(selectedIncident.id)
        : await investigateIncident(selectedIncident.id);
    setActionBusy(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Transition conflict (${res.errorCode || "409"}): ${res.error || "Invalid lifecycle state."}`
        );
      } else {
        setTimelineError(
          formatMutationError(res.status, res.error, `Unable to ${kind} incident.`)
        );
      }
      return;
    }

    setSelectedIncident(res.data);
    setNotice(`Incident ${res.data.id.slice(0, 8)} moved to ${res.data.status}.`);
    await Promise.all([openIncidentDetail(res.data), loadAll()]);
  }

  function handleRequestGuardedAction(event: React.FormEvent) {
    event.preventDefault();
    setActionFormError(null);
    if (actionReason.trim().length < 3) {
      setActionFormError("Reason must be at least 3 characters.");
      return;
    }
    if (pendingAction === "suppress") {
      const parsed = new Date(actionSuppressUntil);
      if (Number.isNaN(parsed.getTime()) || parsed.getTime() <= Date.now()) {
        setActionFormError("Suppression end time must be a valid future date and time.");
        return;
      }
    }
    setActionConfirmOpen(true);
  }

  async function executeGuardedAction() {
    if (!selectedIncident || !pendingAction || actionBusy) return;
    setActionBusy(true);
    setActionConfirmOpen(false);
    setActionFormError(null);
    setPolicyNotice(null);
    setNotice(null);

    const reason = actionReason.trim();
    let res;
    if (pendingAction === "suppress") {
      res = await suppressIncident(selectedIncident.id, {
        suppressed_until: new Date(actionSuppressUntil).toISOString(),
        reason,
      });
    } else if (pendingAction === "unsuppress") {
      res = await unsuppressIncident(selectedIncident.id, reason);
    } else if (pendingAction === "resolve") {
      res = await resolveIncident(selectedIncident.id, reason);
    } else if (pendingAction === "reopen") {
      res = await reopenIncident(selectedIncident.id, reason);
    } else {
      res = await closeIncident(selectedIncident.id, reason);
    }
    setActionBusy(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Transition conflict (${res.errorCode || "409"}): ${res.error || "Action rejected by lifecycle state."}`
        );
        setPendingAction(null);
      } else {
        setActionFormError(
          formatMutationError(res.status, res.error, `Unable to ${pendingAction} incident.`)
        );
      }
      return;
    }

    setPendingAction(null);
    setActionReason("");
    setSelectedIncident(res.data);
    setNotice(`Incident ${res.data.id.slice(0, 8)} status is now ${res.data.status}.`);
    await Promise.all([openIncidentDetail(res.data), loadAll()]);
  }

  async function handleAddComment(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedIncident || commentSubmitting || !commentText.trim()) return;
    setCommentSubmitting(true);
    setTimelineError(null);

    const res = await addIncidentComment(selectedIncident.id, commentText.trim());
    setCommentSubmitting(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Comment rejected (${res.errorCode || "409"}): ${res.error || "Incident is closed."}`
        );
      } else {
        setTimelineError(formatMutationError(res.status, res.error, "Unable to add comment."));
      }
      return;
    }

    setCommentText("");
    setTimeline((prev) => [...prev, res.data!]);
  }

  function handleRequestScopedConfirm(event: React.FormEvent) {
    event.preventDefault();
    setScopedError(null);
    if (scopedReason.trim().length < 3) {
      setScopedError("Maintenance suppression reason must be at least 3 characters.");
      return;
    }
    if (scopedResourceId.trim() && !scopedResourceType.trim()) {
      setScopedError("Resource type is required when Resource ID is specified.");
      return;
    }
    const parsedUntil = new Date(scopedUntil);
    if (Number.isNaN(parsedUntil.getTime()) || parsedUntil.getTime() <= Date.now()) {
      setScopedError("Suppression end time must be in the future.");
      return;
    }
    const maxNum = Number(scopedMaxItems);
    if (!Number.isInteger(maxNum) || maxNum < 1 || maxNum > 200) {
      setScopedError("Max items must be an integer between 1 and 200.");
      return;
    }
    setScopedConfirmOpen(true);
  }

  async function executeScopedSuppression() {
    if (scopedSubmitting) return;
    setScopedSubmitting(true);
    setScopedConfirmOpen(false);
    setScopedError(null);
    setPolicyNotice(null);

    const res = await suppressScopedIncidents({
      source_subsystem: scopedSubsystem,
      suppressed_until: new Date(scopedUntil).toISOString(),
      reason: scopedReason.trim(),
      resource_type: scopedResourceType.trim() || null,
      resource_id: scopedResourceId.trim() || null,
      max_items: Number(scopedMaxItems),
    });
    setScopedSubmitting(false);

    if (!res.ok || !res.data) {
      if (res.status === 409) {
        setPolicyNotice(
          `Suppression rejected (${res.errorCode || "409"}): ${res.error || "Invalid suppression parameters."}`
        );
      } else {
        setScopedError(
          formatMutationError(res.status, res.error, "Unable to suppress scoped incidents.")
        );
      }
      return;
    }

    setScopedResult(res.data);
    setScopedReason("");
    setNotice(
      `Suppressed ${res.data.suppressed_count} ${res.data.source_subsystem} incident(s) for maintenance.`
    );
    await loadAll();
  }

  function openCreateChannelModal() {
    setEditingChannel(null);
    setChName("");
    setChType("IN_APP");
    setChMinSeverity("MEDIUM");
    setChWebhookUrl("");
    setChEmailRecipients("");
    setChSecret("");
    setChEnabled(true);
    setChFormError(null);
    setChannelModalOpen(true);
  }

  function openEditChannelModal(ch: AlertChannel) {
    setEditingChannel(ch);
    setChName(ch.name);
    setChType(ch.channel_type);
    setChMinSeverity(ch.min_severity);
    setChWebhookUrl(typeof ch.config_json.url === "string" ? ch.config_json.url : "");
    setChEmailRecipients(
      Array.isArray(ch.config_json.recipients)
        ? ch.config_json.recipients.map(String).join(", ")
        : ""
    );
    setChSecret("");
    setChEnabled(ch.is_enabled);
    setChFormError(null);
    setChannelModalOpen(true);
  }

  function closeChannelModal() {
    setChSecret("");
    setChConfirmOpen(false);
    setChannelModalOpen(false);
    setEditingChannel(null);
  }

  function handleChannelFormSubmit(event: React.FormEvent) {
    event.preventDefault();
    setChFormError(null);
    if (!chName.trim()) {
      setChFormError("Channel name is required.");
      return;
    }
    if (chType === "WEBHOOK" && !chWebhookUrl.trim()) {
      setChFormError("Webhook URL is required for WEBHOOK channels.");
      return;
    }
    const needsConfirm =
      Boolean(editingChannel) &&
      (Boolean(chSecret.trim()) || (editingChannel!.is_enabled && !chEnabled));
    if (needsConfirm) {
      setChConfirmOpen(true);
      return;
    }
    void executeSaveChannel();
  }

  async function executeSaveChannel() {
    if (chSubmitting) return;
    setChSubmitting(true);
    setChConfirmOpen(false);
    setChFormError(null);
    setPolicyNotice(null);

    // Capture secret locally and wipe React state immediately before network I/O
    // so secret material never lingers in memory on success OR failure.
    const secretToSend = chSecret.trim() || null;
    setChSecret("");

    const cfg: Record<string, unknown> = {};
    if (chType === "WEBHOOK") {
      cfg.url = chWebhookUrl.trim();
    } else if (chType === "EMAIL") {
      const recipients = chEmailRecipients
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      if (recipients.length > 0) cfg.recipients = recipients;
    }

    const res = editingChannel
      ? await updateAlertChannel(editingChannel.id, {
          name: chName.trim(),
          min_severity: chMinSeverity,
          config_json: Object.keys(cfg).length > 0 ? cfg : undefined,
          secret: secretToSend,
          is_enabled: chEnabled,
        })
      : await createAlertChannel({
          name: chName.trim(),
          channel_type: chType,
          min_severity: chMinSeverity,
          config_json: cfg,
          secret: secretToSend,
          is_enabled: chEnabled,
        });

    setChSubmitting(false);

    if (!res.ok || !res.data) {
      if (res.status === 409 || res.status === 422) {
        setChFormError(
          `${res.errorCode || res.status}: ${res.error || "Invalid alert channel configuration."}`
        );
      } else {
        setChFormError(
          formatMutationError(res.status, res.error, "Unable to save alert channel.")
        );
      }
      return;
    }

    setNotice(
      editingChannel
        ? `Alert channel "${res.data.name}" updated.`
        : `Alert channel "${res.data.name}" created.`
    );
    closeChannelModal();
    await loadAll();
  }

  async function handleMarkInboxRead(notifId: string) {
    if (markingReadId) return;
    setMarkingReadId(notifId);
    setError(null);
    const res = await markInAppNotificationRead(notifId);
    setMarkingReadId(null);

    if (!res.ok || !res.data) {
      setError(formatMutationError(res.status, res.error, "Unable to mark notification read."));
      return;
    }
    setNotice("Notification marked read for the shared tenant NOC team.");
    await loadAll();
  }

  const incidentColumns: DataTableColumn<OperationalIncident>[] = [
    {
      key: "title",
      header: "Incident / Resource",
      render: (i) => (
        <div className="max-w-xs">
          <p className="truncate font-medium text-slate-900">{i.title}</p>
          <p className="font-mono text-xs text-slate-500">
            {i.source_subsystem} · {i.resource_type}:{i.resource_id.slice(0, 8)} (x
            {i.occurrence_count})
          </p>
        </div>
      ),
    },
    {
      key: "severity",
      header: "Severity",
      render: (i) => (
        <div className="flex items-center gap-1.5">
          <StatusBadge label={i.severity} tone={toneForStatus(i.severity)} />
          {i.escalation_level > 0 && (
            <span className="rounded bg-rose-100 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-rose-800">
              L{i.escalation_level}
            </span>
          )}
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (i) => <StatusBadge label={i.status} tone={toneForStatus(i.status)} dot />,
    },
    {
      key: "sla",
      header: "SLA / Suppressed Until",
      render: (i) => (
        <span className="text-xs text-slate-600">
          {i.status === "SUPPRESSED" && i.suppressed_until
            ? `Until ${new Date(i.suppressed_until).toLocaleString()}`
            : i.resolve_sla_due_at
              ? `Resolve due ${new Date(i.resolve_sla_due_at).toLocaleString()}`
              : "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Inspect",
      align: "right",
      render: (i) => (
        <button
          type="button"
          onClick={() => void openIncidentDetail(i)}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Timeline &amp; Actions
        </button>
      ),
    },
  ];

  const channelColumns: DataTableColumn<AlertChannel>[] = [
    {
      key: "name",
      header: "Channel",
      render: (c) => (
        <div>
          <p className="font-medium text-slate-900">{c.name}</p>
          <p className="font-mono text-xs text-slate-500">{c.channel_type}</p>
        </div>
      ),
    },
    {
      key: "severity",
      header: "Min Severity",
      render: (c) => <StatusBadge label={c.min_severity} tone={toneForStatus(c.min_severity)} />,
    },
    {
      key: "secret",
      header: "Secret Status",
      render: (c) => (
        <span className="text-xs text-slate-600">
          {c.has_secret ? `Encrypted (v${c.secret_key_version ?? 1})` : "None"}
        </span>
      ),
    },
    {
      key: "enabled",
      header: "State",
      render: (c) => (
        <StatusBadge
          label={c.is_enabled ? "ENABLED" : "DISABLED"}
          tone={c.is_enabled ? "success" : "neutral"}
          dot
        />
      ),
    },
    {
      key: "actions",
      header: "Manage",
      align: "right",
      render: (c) =>
        canManageAlerts ? (
          <button
            type="button"
            onClick={() => openEditChannelModal(c)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Edit / Rotate
          </button>
        ) : null,
    },
  ];

  const inboxColumns: DataTableColumn<IncidentNotification>[] = [
    {
      key: "event",
      header: "Alert Event",
      render: (n) => (
        <div className="max-w-xs">
          <p className="truncate font-medium text-slate-900">
            {String(n.payload_json?.title || n.event_type)}
          </p>
          <p className="font-mono text-xs text-slate-500">
            {n.event_type} · Incident {n.incident_id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      key: "read",
      header: "Inbox State",
      render: (n) => (
        <StatusBadge
          label={n.read_at ? "READ" : "UNREAD"}
          tone={n.read_at ? "neutral" : "warning"}
          dot
        />
      ),
    },
    {
      key: "created",
      header: "Sent",
      render: (n) => (
        <span className="text-xs text-slate-500">
          {new Date(n.sent_at || n.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (n) =>
        canManageIncidents && !n.read_at ? (
          <button
            type="button"
            disabled={markingReadId === n.id}
            onClick={() => void handleMarkInboxRead(n.id)}
            className="rounded-lg border border-sky-200 bg-sky-50 px-2.5 py-1 text-xs font-medium text-sky-800 hover:bg-sky-100 disabled:opacity-50"
          >
            {markingReadId === n.id ? "Marking..." : "Mark Read"}
          </button>
        ) : null,
    },
  ];

  const deliveryColumns: DataTableColumn<IncidentNotification>[] = [
    {
      key: "event",
      header: "Event / Incident",
      render: (n) => (
        <div>
          <p className="font-medium text-slate-900">{n.event_type}</p>
          <p className="font-mono text-xs text-slate-500">
            Incident {n.incident_id.slice(0, 8)} · Channel {n.channel_id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Delivery Status",
      render: (n) => <StatusBadge label={n.status} tone={toneForStatus(n.status)} dot />,
    },
    {
      key: "attempts",
      header: "Attempts",
      align: "center",
      render: (n) => (
        <span className="font-mono text-xs">
          {n.attempts}/{n.max_attempts}
        </span>
      ),
    },
    {
      key: "error",
      header: "HTTP / Error",
      render: (n) => (
        <span className="block max-w-xs truncate font-mono text-xs text-slate-600">
          {n.last_http_status ? `HTTP ${n.last_http_status} ` : ""}
          {n.last_error || "—"}
        </span>
      ),
    },
  ];

  const activeCount = incidents.filter((i) =>
    ["OPEN", "ACKNOWLEDGED", "INVESTIGATING"].includes(i.status)
  ).length;
  const escalatedCount = incidents.filter((i) => i.escalation_level > 0).length;
  const unreadCount = inbox.filter((n) => !n.read_at).length;

  const allowedNext = selectedIncident ? ALLOWED_TRANSITIONS[selectedIncident.status] : [];

  return (
    <PermissionGate
      anyOf={["ops.read", "ops.incidents.manage", "ops.alerts.manage"]}
      showForbidden
    >
      <div className="space-y-6">
        <PageHeader
          eyebrow="Incident Management & NOC"
          title="Incidents & NOC Alerting"
          description="Tenant operational incident lifecycle, bounded maintenance suppression, write-only alert channel routing, and shared NOC inbox."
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
              {canManageAlerts && (
                <button
                  type="button"
                  onClick={openCreateChannelModal}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  Create Alert Channel
                </button>
              )}
            </div>
          }
        />

        {!canRead && (
          <div
            role="status"
            className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900"
          >
            Your account does not hold the <code className="font-mono">ops.read</code> permission,
            so incident lists, alert channel directories, and NOC inbox items are hidden. Authorized
            write workflows remain available below.
          </div>
        )}

        {error && (
          <ErrorBanner message={error} onRetry={canRead ? () => void loadAll() : undefined} />
        )}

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

        {canRead && (
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              title="Active Incidents (Page)"
              value={activeCount}
              subtitle={`${incidents.length} loaded in current view`}
              icon={<AlertOctagon className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
            <KpiCard
              title="SLA Escalated"
              value={escalatedCount}
              subtitle="Level 1 or Level 2 SLA breaches"
              icon={<ShieldAlert className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
            <KpiCard
              title="Alert Channels"
              value={channels.length}
              subtitle={`${channels.filter((c) => c.is_enabled).length} enabled`}
              icon={<CheckCircle2 className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
            <KpiCard
              title="Unread NOC Inbox"
              value={unreadCount}
              subtitle="Shared tenant IN_APP notifications"
              icon={<Bell className="h-4 w-4" aria-hidden="true" />}
              loading={loading}
            />
          </section>
        )}

        <div
          role="tablist"
          aria-label="Incident and NOC sections"
          className="flex flex-wrap gap-2 border-b border-slate-200"
        >
          {(
            [
              ["incidents", "Incidents & Timeline", canRead],
              ["suppression", "Maintenance Suppression", canManageIncidents || canRead],
              ["channels", "Alert Channels", canRead || canManageAlerts],
              ["inbox", "NOC Inbox & Delivery Audit", canRead],
            ] as const
          )
            .filter(([, , visible]) => visible)
            .map(([key, label]) => (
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

        {activeTab === "incidents" && canRead && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
              <select
                aria-label="Filter incidents by status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setIncidentOffset(0);
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
              >
                <option value="ALL">All statuses</option>
                <option value="OPEN">Open</option>
                <option value="ACKNOWLEDGED">Acknowledged</option>
                <option value="INVESTIGATING">Investigating</option>
                <option value="SUPPRESSED">Suppressed</option>
                <option value="RESOLVED">Resolved</option>
                <option value="CLOSED">Closed</option>
              </select>
              <select
                aria-label="Filter incidents by severity"
                value={severityFilter}
                onChange={(e) => {
                  setSeverityFilter(e.target.value);
                  setIncidentOffset(0);
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
              >
                <option value="ALL">All severities</option>
                {SEVERITIES.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter incidents by subsystem"
                value={subsystemFilter}
                onChange={(e) => {
                  setSubsystemFilter(e.target.value);
                  setIncidentOffset(0);
                }}
                className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
              >
                <option value="ALL">All subsystems</option>
                {SUBSYSTEMS.map((sub) => (
                  <option key={sub} value={sub}>
                    {sub}
                  </option>
                ))}
              </select>
            </div>

            <DataTable
              columns={incidentColumns}
              rows={incidents}
              rowKey={(i) => i.id}
              loading={loading}
              emptyTitle="No incidents match filters"
              emptyDescription="No tenant operational incidents were returned for the selected filters."
              caption="Operational incidents"
            />

            {(incidentOffset > 0 || incidents.length === PAGE_SIZE) && (
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  disabled={incidentOffset === 0}
                  onClick={() => setIncidentOffset((o) => Math.max(0, o - PAGE_SIZE))}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-50"
                >
                  <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                  Previous
                </button>
                <button
                  type="button"
                  disabled={incidents.length < PAGE_SIZE}
                  onClick={() => setIncidentOffset((o) => o + PAGE_SIZE)}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 disabled:opacity-50"
                >
                  Next
                  <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            )}
          </div>
        )}

        {activeTab === "suppression" && (
          <div className="space-y-4">
            {scopedResult && (
              <div
                role="status"
                className={`rounded-xl border px-4 py-3 text-sm ${
                  scopedResult.truncated
                    ? "border-amber-300 bg-amber-50 text-amber-900"
                    : "border-emerald-200 bg-emerald-50 text-emerald-800"
                }`}
              >
                <p className="font-medium">
                  Suppressed {scopedResult.suppressed_count} active {scopedResult.source_subsystem}{" "}
                  incident(s).
                </p>
                {scopedResult.truncated && (
                  <p className="mt-1 text-xs">
                    <strong>Truncated at batch limit:</strong> Additional matching active incidents
                    remain unsuppressed beyond the requested cap (max 200 per batch). Run another
                    batch if needed.
                  </p>
                )}
              </div>
            )}

            {!canManageIncidents ? (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
                Scoped maintenance suppression requires the{" "}
                <code className="font-mono">ops.incidents.manage</code> permission.
              </div>
            ) : (
              <form
                onSubmit={handleRequestScopedConfirm}
                className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
              >
                <div className="flex items-center gap-2">
                  <BellOff className="h-4 w-4 text-amber-600" aria-hidden="true" />
                  <h2 className="text-sm font-semibold text-slate-900">
                    Scoped Maintenance Suppression
                  </h2>
                </div>
                <p className="text-xs text-slate-600">
                  Atomically suppresses matching active tenant incidents (OPEN, ACKNOWLEDGED,
                  INVESTIGATING) up to 200 per batch. Suppressions automatically expire when the
                  window ends.
                </p>
                {scopedError && <ErrorBanner message={scopedError} />}
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  <div>
                    <label
                      htmlFor="scoped-sub"
                      className="block text-xs font-medium text-slate-700"
                    >
                      Source subsystem
                    </label>
                    <select
                      id="scoped-sub"
                      value={scopedSubsystem}
                      onChange={(e) => setScopedSubsystem(e.target.value as IncidentSubsystem)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                    >
                      {SUBSYSTEMS.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label
                      htmlFor="scoped-until"
                      className="block text-xs font-medium text-slate-700"
                    >
                      Suppress until (local time, converted to UTC)
                    </label>
                    <input
                      id="scoped-until"
                      type="datetime-local"
                      required
                      value={scopedUntil}
                      onChange={(e) => setScopedUntil(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="scoped-max"
                      className="block text-xs font-medium text-slate-700"
                    >
                      Max items (1–200)
                    </label>
                    <input
                      id="scoped-max"
                      type="number"
                      min={1}
                      max={200}
                      required
                      value={scopedMaxItems}
                      onChange={(e) => setScopedMaxItems(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="scoped-rtype"
                      className="block text-xs font-medium text-slate-700"
                    >
                      Resource type (optional)
                    </label>
                    <input
                      id="scoped-rtype"
                      type="text"
                      maxLength={64}
                      value={scopedResourceType}
                      onChange={(e) => setScopedResourceType(e.target.value)}
                      placeholder="e.g. router"
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="scoped-rid"
                      className="block text-xs font-medium text-slate-700"
                    >
                      Resource ID (optional)
                    </label>
                    <input
                      id="scoped-rid"
                      type="text"
                      maxLength={120}
                      value={scopedResourceId}
                      onChange={(e) => setScopedResourceId(e.target.value)}
                      placeholder="Requires resource type"
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                    />
                  </div>
                </div>
                <div>
                  <label
                    htmlFor="scoped-reason"
                    className="block text-xs font-medium text-slate-700"
                  >
                    Maintenance reason (required, 3–500 chars)
                  </label>
                  <textarea
                    id="scoped-reason"
                    rows={3}
                    required
                    minLength={3}
                    maxLength={500}
                    value={scopedReason}
                    onChange={(e) => setScopedReason(e.target.value)}
                    placeholder="Planned core router firmware maintenance window"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={scopedSubmitting}
                    className="rounded-lg bg-amber-600 px-4 py-2 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                  >
                    {scopedSubmitting ? "Suppressing..." : "Suppress matching incidents"}
                  </button>
                </div>
              </form>
            )}
          </div>
        )}

        {activeTab === "channels" && (
          <div className="space-y-4">
            <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
              Channel secrets are strictly write-only and encrypted server-side with channel-bound
              AES-256-GCM AAD. Managing channels requires{" "}
              <code className="font-mono">ops.alerts.manage</code> (ISP Owner).
            </div>
            {canRead && (
              <DataTable
                columns={channelColumns}
                rows={channels}
                rowKey={(c) => c.id}
                loading={loading}
                emptyTitle="No alert channels configured"
                emptyDescription="Create an IN_APP, WEBHOOK, EMAIL, or SMS channel to route incident notifications."
                caption="Tenant alert channels"
              />
            )}
          </div>
        )}

        {activeTab === "inbox" && canRead && (
          <div className="space-y-6">
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">
                  Shared Tenant NOC Inbox (IN_APP)
                </h2>
                <label className="inline-flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={inboxUnreadOnly}
                    onChange={(e) => {
                      setInboxUnreadOnly(e.target.checked);
                      setInboxOffset(0);
                    }}
                  />
                  Unread only
                </label>
              </div>
              <DataTable
                columns={inboxColumns}
                rows={inbox}
                rowKey={(n) => n.id}
                loading={loading}
                emptyTitle="No NOC inbox alerts"
                emptyDescription="No published IN_APP incident notifications match the filter."
                caption="Shared NOC inbox"
              />
            </div>

            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold text-slate-900">
                  Notification Delivery Audit
                </h2>
                <select
                  aria-label="Filter deliveries by status"
                  value={deliveryStatusFilter}
                  onChange={(e) => setDeliveryStatusFilter(e.target.value)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                >
                  <option value="ALL">All delivery statuses</option>
                  <option value="PENDING">Pending</option>
                  <option value="SENT">Sent</option>
                  <option value="RETRY_SCHEDULED">Retry Scheduled</option>
                  <option value="DEAD_LETTER">Dead Letter</option>
                  <option value="SUPPRESSED">Suppressed</option>
                </select>
              </div>
              <DataTable
                columns={deliveryColumns}
                rows={deliveries}
                rowKey={(n) => n.id}
                loading={loading}
                emptyTitle="No delivery records"
                emptyDescription="Outbound webhook, email, SMS, and in-app delivery records appear here."
                caption="Notification delivery audit"
              />
            </div>
          </div>
        )}

        {/* Incident Detail & Append-Only Timeline Modal */}
        <Modal
          open={selectedIncident !== null && pendingAction === null}
          title={selectedIncident?.title || "Incident details"}
          description={
            selectedIncident
              ? `${selectedIncident.source_subsystem} · ${selectedIncident.status} · Escalation L${selectedIncident.escalation_level}`
              : undefined
          }
          onClose={() => setSelectedIncident(null)}
          maxWidthClass="max-w-3xl"
        >
          {selectedIncident && (
            <div className="space-y-4">
              {timelineError && <ErrorBanner message={timelineError} />}
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="font-medium text-slate-900">{selectedIncident.summary}</p>
                <p className="mt-1 font-mono text-slate-600">
                  Resource: {selectedIncident.resource_type} / {selectedIncident.resource_id} ·
                  Occurrences: {selectedIncident.occurrence_count}
                </p>
                {selectedIncident.resolution_notes && (
                  <p className="mt-1 text-slate-700">
                    Resolution notes: {selectedIncident.resolution_notes}
                  </p>
                )}
              </div>

              {canManageIncidents && allowedNext.length > 0 && (
                <div className="flex flex-wrap gap-2">
                  {allowedNext.includes("ACKNOWLEDGED") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => void handleQuickTransition("acknowledge")}
                      className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                    >
                      Acknowledge
                    </button>
                  )}
                  {allowedNext.includes("INVESTIGATING") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => void handleQuickTransition("investigate")}
                      className="rounded-lg border border-sky-300 bg-sky-50 px-3 py-1.5 text-xs font-medium text-sky-900 hover:bg-sky-100 disabled:opacity-50"
                    >
                      Start Investigating
                    </button>
                  )}
                  {allowedNext.includes("SUPPRESSED") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => {
                        setActionFormError(null);
                        setActionReason("");
                        setActionSuppressUntil(defaultSuppressUntilLocal());
                        setPendingAction("suppress");
                      }}
                      className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
                    >
                      Suppress
                    </button>
                  )}
                  {selectedIncident.status === "SUPPRESSED" && allowedNext.includes("OPEN") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => {
                        setActionFormError(null);
                        setActionReason("");
                        setPendingAction("unsuppress");
                      }}
                      className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
                    >
                      Unsuppress
                    </button>
                  )}
                  {allowedNext.includes("RESOLVED") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => {
                        setActionFormError(null);
                        setActionReason("");
                        setPendingAction("resolve");
                      }}
                      className="rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-900 hover:bg-emerald-100"
                    >
                      Resolve
                    </button>
                  )}
                  {selectedIncident.status === "RESOLVED" && allowedNext.includes("OPEN") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => {
                        setActionFormError(null);
                        setActionReason("");
                        setPendingAction("reopen");
                      }}
                      className="rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-900 hover:bg-amber-100"
                    >
                      Reopen
                    </button>
                  )}
                  {allowedNext.includes("CLOSED") && (
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() => {
                        setActionFormError(null);
                        setActionReason("");
                        setPendingAction("close");
                      }}
                      className="rounded-lg border border-rose-300 bg-rose-50 px-3 py-1.5 text-xs font-medium text-rose-900 hover:bg-rose-100"
                    >
                      Close (Terminal)
                    </button>
                  )}
                </div>
              )}

              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Append-Only Timeline
                </h3>
                {timelineLoading ? (
                  <p className="py-3 text-xs text-slate-500">Loading timeline events...</p>
                ) : timeline.length === 0 ? (
                  <p className="py-3 text-xs text-slate-500">No timeline events recorded.</p>
                ) : (
                  <div className="mt-2 max-h-60 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200 text-xs">
                    {timeline.map((ev) => (
                      <div key={ev.id} className="p-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-slate-900">{ev.event_type}</span>
                          <span className="text-slate-500">
                            {new Date(ev.created_at).toLocaleString()}
                          </span>
                        </div>
                        <p className="text-slate-600">
                          {ev.status_before || "—"} → {ev.status_after || "—"} · {ev.actor_type}
                        </p>
                        {ev.reason && <p className="mt-1 text-slate-700">{ev.reason}</p>}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {canManageIncidents && selectedIncident.status !== "CLOSED" && (
                <form onSubmit={handleAddComment} className="flex gap-2">
                  <input
                    type="text"
                    aria-label="Add operator comment"
                    maxLength={500}
                    value={commentText}
                    onChange={(e) => setCommentText(e.target.value)}
                    placeholder="Add append-only investigation note..."
                    className="flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                  />
                  <button
                    type="submit"
                    disabled={commentSubmitting || !commentText.trim()}
                    className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-900 disabled:opacity-50"
                  >
                    {commentSubmitting ? "Posting..." : "Post Comment"}
                  </button>
                </form>
              )}
            </div>
          )}
        </Modal>

        {/* Guarded Lifecycle Action Reason Modal -> ConfirmDialog */}
        <Modal
          open={pendingAction !== null && !actionConfirmOpen}
          title={pendingAction ? `Incident action: ${pendingAction.toUpperCase()}` : "Action"}
          onClose={() => setPendingAction(null)}
          disabled={actionBusy}
        >
          {actionFormError && <ErrorBanner message={actionFormError} className="mb-3" />}
          <form onSubmit={handleRequestGuardedAction} className="space-y-4">
            {pendingAction === "suppress" && (
              <div>
                <label
                  htmlFor="action-until"
                  className="block text-sm font-medium text-slate-700"
                >
                  Suppress until (future local time)
                </label>
                <input
                  id="action-until"
                  type="datetime-local"
                  required
                  value={actionSuppressUntil}
                  onChange={(e) => setActionSuppressUntil(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
            )}
            <div>
              <label htmlFor="action-reason" className="block text-sm font-medium text-slate-700">
                Reason / notes (required, 3–500 chars)
              </label>
              <textarea
                id="action-reason"
                rows={3}
                required
                minLength={3}
                maxLength={500}
                value={actionReason}
                onChange={(e) => setActionReason(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setPendingAction(null)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Back
              </button>
              <button
                type="submit"
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700"
              >
                Continue to confirmation
              </button>
            </div>
          </form>
        </Modal>

        <ConfirmDialog
          open={actionConfirmOpen}
          title={`Confirm ${pendingAction || "incident"} transition?`}
          description={`Apply ${pendingAction?.toUpperCase()} to incident ${selectedIncident?.id.slice(0, 8) || ""} with reason: "${actionReason.trim()}"?`}
          confirmLabel={`Confirm ${pendingAction || "action"}`}
          variant={pendingAction === "close" || pendingAction === "suppress" ? "danger" : "primary"}
          loading={actionBusy}
          onConfirm={() => void executeGuardedAction()}
          onCancel={() => setActionConfirmOpen(false)}
        />

        {/* Scoped Suppression Confirmation */}
        <ConfirmDialog
          open={scopedConfirmOpen}
          title="Suppress matching active incidents?"
          description={`Atomically suppress up to ${scopedMaxItems} active ${scopedSubsystem} incidents until ${new Date(scopedUntil).toLocaleString()} with reason: "${scopedReason.trim()}"?`}
          confirmLabel="Confirm scoped suppression"
          variant="danger"
          loading={scopedSubmitting}
          onConfirm={() => void executeScopedSuppression()}
          onCancel={() => setScopedConfirmOpen(false)}
        />

        {/* Alert Channel Create / Edit Modal (Write-Only Secret) */}
        <Modal
          open={channelModalOpen && !chConfirmOpen}
          title={editingChannel ? `Edit Channel — ${editingChannel.name}` : "Create Alert Channel"}
          description="Secrets are strictly write-only and cleared from memory immediately upon submission."
          onClose={closeChannelModal}
          disabled={chSubmitting}
        >
          {chFormError && <ErrorBanner message={chFormError} className="mb-3" />}
          <form onSubmit={handleChannelFormSubmit} className="space-y-4">
            <div>
              <label htmlFor="ch-name" className="block text-sm font-medium text-slate-700">
                Channel name
              </label>
              <input
                id="ch-name"
                type="text"
                required
                maxLength={120}
                value={chName}
                onChange={(e) => setChName(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
              />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="ch-type" className="block text-sm font-medium text-slate-700">
                  Channel type
                </label>
                <select
                  id="ch-type"
                  disabled={Boolean(editingChannel)}
                  value={chType}
                  onChange={(e) => setChType(e.target.value as AlertChannelType)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm disabled:bg-slate-100"
                >
                  {CHANNEL_TYPES.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label htmlFor="ch-sev" className="block text-sm font-medium text-slate-700">
                  Minimum severity
                </label>
                <select
                  id="ch-sev"
                  value={chMinSeverity}
                  onChange={(e) => setChMinSeverity(e.target.value as IncidentSeverity)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                >
                  {SEVERITIES.map((s) => (
                    <option key={s} value={s}>
                      {s}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            {chType === "WEBHOOK" && (
              <div>
                <label htmlFor="ch-url" className="block text-sm font-medium text-slate-700">
                  Webhook URL (HTTPS public endpoint)
                </label>
                <input
                  id="ch-url"
                  type="url"
                  required
                  value={chWebhookUrl}
                  onChange={(e) => setChWebhookUrl(e.target.value)}
                  placeholder="https://alerts.example.com/wiflow-hook"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
            )}
            {chType === "EMAIL" && (
              <div>
                <label htmlFor="ch-emails" className="block text-sm font-medium text-slate-700">
                  Recipients (comma-separated)
                </label>
                <input
                  id="ch-emails"
                  type="text"
                  value={chEmailRecipients}
                  onChange={(e) => setChEmailRecipients(e.target.value)}
                  placeholder="noc@isp.example, oncall@isp.example"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
            )}
            {(chType === "WEBHOOK" || chType === "SMS") && (
              <div>
                <label htmlFor="ch-secret" className="block text-sm font-medium text-slate-700">
                  {editingChannel
                    ? "Rotate write-only secret (leave blank to keep existing)"
                    : "Write-only HMAC / signing secret"}
                </label>
                <input
                  id="ch-secret"
                  type="password"
                  autoComplete="new-password"
                  maxLength={512}
                  value={chSecret}
                  onChange={(e) => setChSecret(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
            )}
            <label className="inline-flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={chEnabled}
                onChange={(e) => setChEnabled(e.target.checked)}
              />
              Channel enabled
            </label>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={closeChannelModal}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={chSubmitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {chSubmitting ? "Saving..." : editingChannel ? "Save changes" : "Create channel"}
              </button>
            </div>
          </form>
        </Modal>

        <ConfirmDialog
          open={chConfirmOpen}
          title="Confirm alert channel update?"
          description={`Apply changes to "${editingChannel?.name || ""}"${chSecret.trim() ? " (including rotating the encrypted channel secret)" : ""}${editingChannel?.is_enabled && !chEnabled ? " (disabling notifications on this channel)" : ""}?`}
          confirmLabel="Save channel changes"
          variant="danger"
          loading={chSubmitting}
          onConfirm={() => void executeSaveChannel()}
          onCancel={() => setChConfirmOpen(false)}
        />
      </div>
    </PermissionGate>
  );
}
