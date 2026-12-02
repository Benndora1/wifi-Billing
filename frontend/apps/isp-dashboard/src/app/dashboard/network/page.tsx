"use client";

import type {
  MonitoredRouterItem,
  NetworkFleetSummary,
  NetworkSession,
  NetworkSite,
  OperationalIncident,
  RadiusNasSyncResult,
  RadiusOperationalSummary,
  RouterDiagnostics,
  RouterHealthMetric,
  RouterPollSweepResult,
  RouterRecord,
  UsageAggregate,
} from "@wiflow/types";
import {
  Activity,
  KeyRound,
  MapPin,
  Plus,
  Radio,
  RefreshCw,
  Server,
  ShieldCheck,
  Wifi,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  KpiCard,
  Modal,
  PageHeader,
  PermissionGate,
  StatusBadge,
  ViewModeToggle,
  toneForStatus,
  type DataTableColumn,
  type ViewMode,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { acknowledgeIncident, listIncidents } from "@/lib/api/incidents";
import {
  createNetworkSite,
  getNetworkFleetSummary,
  getRadiusOperationalSummary,
  getRouterDiagnostics,
  listMonitoredRouters,
  listNetworkSessions,
  listNetworkSites,
  listRouterHealthMetrics,
  listRouters,
  listUsageAggregates,
  pollTenantRouters,
  registerRouter,
  rotateRouterCredential,
  runRouterHealthCheck,
  syncRouterNas,
} from "@/lib/api/network";

import { NETWORK_ROUTE_PERMISSIONS } from "@/lib/navigation";

import { NocOverviewPanel } from "./NocOverviewPanel";
import {
  InventoryRouterCardGrid,
  MonitoredRouterCardGrid,
} from "./RouterCardGrid";

type NetworkTab = "fleet" | "sites" | "sessions";

const ROUTERS_PAGE_SIZE = 20;
const NAS_ID_RE = /^[a-zA-Z0-9._-]+$/;
const SITE_CODE_RE = /^[a-zA-Z0-9_-]+$/;

function formatBytes(octets: number): string {
  if (octets >= 1024 ** 3) return `${(octets / 1024 ** 3).toFixed(2)} GB`;
  if (octets >= 1024 ** 2) return `${(octets / 1024 ** 2).toFixed(1)} MB`;
  if (octets >= 1024) return `${(octets / 1024).toFixed(1)} KB`;
  return `${octets} B`;
}

function formatDuration(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

export default function NetworkPage() {
  const { hasPermission } = useAuth();
  const canReadOps = hasPermission("ops.read");
  const canManageIncidents = hasPermission("ops.incidents.manage");
  const canReadRouters = hasPermission("network.routers.read");
  const canManageRouters = hasPermission("network.routers.manage");
  const canCheckRouters = hasPermission("network.routers.check");
  const canReadSites = hasPermission("network.sites.read");
  const canManageSites = hasPermission("network.sites.manage");

  const defaultTab: NetworkTab =
    canReadOps || canReadRouters ? "fleet" : canReadSites || canManageSites ? "sites" : "fleet";
  const [activeTab, setActiveTab] = useState<NetworkTab>(defaultTab);
  const [routerViewMode, setRouterViewMode] = useState<ViewMode>("table");
  const [openIncidents, setOpenIncidents] = useState<OperationalIncident[]>([]);
  const [acknowledgingId, setAcknowledgingId] = useState<string | null>(null);

  // Fleet & Inventory data
  const [fleetSummary, setFleetSummary] = useState<NetworkFleetSummary | null>(null);
  const [monitoredRouters, setMonitoredRouters] = useState<MonitoredRouterItem[]>([]);
  const [monitoredTotal, setMonitoredTotal] = useState(0);
  const [inventoryRouters, setInventoryRouters] = useState<RouterRecord[]>([]);
  const [sites, setSites] = useState<NetworkSite[]>([]);
  const [sessions, setSessions] = useState<NetworkSession[]>([]);
  const [usageRows, setUsageRows] = useState<UsageAggregate[]>([]);
  const [radiusSummary, setRadiusSummary] = useState<RadiusOperationalSummary | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Server-backed router filters
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [siteFilter, setSiteFilter] = useState("ALL");
  const [onlyUnhealthy, setOnlyUnhealthy] = useState(false);
  const [routerPage, setRouterPage] = useState(1);

  // Bounded fleet poll state
  const [pollConfirmOpen, setPollConfirmOpen] = useState(false);
  const [polling, setPolling] = useState(false);
  const [pollResult, setPollResult] = useState<RouterPollSweepResult | null>(null);

  // Register Router modal (secrets cleared after EVERY submit — success or failure!)
  const [regOpen, setRegOpen] = useState(false);
  const [regName, setRegName] = useState("");
  const [regSiteId, setRegSiteId] = useState("");
  const [regHost, setRegHost] = useState("");
  const [regPort, setRegPort] = useState("8729");
  const [regUseTls, setRegUseTls] = useState(true);
  const [regNasId, setRegNasId] = useState("");
  const [regNasIp, setRegNasIp] = useState("");
  const [regApiUser, setRegApiUser] = useState("");
  const [regApiPass, setRegApiPass] = useState("");
  const [regRadiusSecret, setRegRadiusSecret] = useState("");
  const [regSubmitting, setRegSubmitting] = useState(false);
  const [regError, setRegError] = useState<string | null>(null);

  // Create Site modal
  const [siteOpen, setSiteOpen] = useState(false);
  const [siteName, setSiteName] = useState("");
  const [siteCode, setSiteCode] = useState("");
  const [siteLocation, setSiteLocation] = useState("");
  const [siteSubmitting, setSiteSubmitting] = useState(false);
  const [siteError, setSiteError] = useState<string | null>(null);

  // Router Detail / Diagnostics / Actions modal
  const [selectedRouter, setSelectedRouter] = useState<{
    id: string;
    name: string;
    nasIdentifier: string;
  } | null>(null);
  const [diagnostics, setDiagnostics] = useState<RouterDiagnostics | null>(null);
  const [routerMetrics, setRouterMetrics] = useState<RouterHealthMetric[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Single-router health check confirmation
  const [healthCheckConfirmOpen, setHealthCheckConfirmOpen] = useState(false);
  const [checkingRouter, setCheckingRouter] = useState(false);
  const [healthCheckOutcome, setHealthCheckOutcome] = useState<RouterHealthMetric | null>(null);

  // NAS sync confirmation
  const [nasSyncConfirmOpen, setNasSyncConfirmOpen] = useState(false);
  const [syncingNas, setSyncingNas] = useState(false);
  const [nasSyncOutcome, setNasSyncOutcome] = useState<RadiusNasSyncResult | null>(null);

  // Credential rotation (explicit ConfirmDialog + immediate secret wipe on success OR failure!)
  const [rotateType, setRotateType] = useState<"ROUTER_API" | "RADIUS_NAS_SECRET">("ROUTER_API");
  const [rotateUsername, setRotateUsername] = useState("");
  const [rotateSecret, setRotateSecret] = useState("");
  const [rotateConfirmOpen, setRotateConfirmOpen] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [rotateNotice, setRotateNotice] = useState<string | null>(null);

  const fetchNetworkData = useCallback(async () => {
    setLoading(true);
    setError(null);

    const [summaryRes, monitoredRes, invRes, sitesRes, sessRes, usageRes, radRes, incRes] =
      await Promise.all([
        canReadOps ? getNetworkFleetSummary() : Promise.resolve(null),
        canReadOps
          ? listMonitoredRouters({
              status: statusFilter !== "ALL" ? statusFilter : undefined,
              site_id: siteFilter !== "ALL" ? siteFilter : undefined,
              only_unhealthy: onlyUnhealthy || undefined,
              limit: ROUTERS_PAGE_SIZE,
              offset: (routerPage - 1) * ROUTERS_PAGE_SIZE,
            })
          : Promise.resolve(null),
        !canReadOps && canReadRouters ? listRouters() : Promise.resolve(null),
        canReadSites ? listNetworkSites() : Promise.resolve(null),
        canReadRouters ? listNetworkSessions(50) : Promise.resolve(null),
        canReadRouters ? listUsageAggregates(50) : Promise.resolve(null),
        canReadOps ? getRadiusOperationalSummary() : Promise.resolve(null),
        canReadOps
          ? listIncidents({ status: "OPEN", limit: 10 }).catch(() => null)
          : Promise.resolve(null),
      ]);

    setLoading(false);
    const errs: string[] = [];

    if (summaryRes) {
      if (summaryRes.ok && summaryRes.data) setFleetSummary(summaryRes.data);
      else errs.push(summaryRes.error || "Unable to load fleet summary.");
    }
    if (monitoredRes) {
      if (monitoredRes.ok && monitoredRes.data) {
        setMonitoredRouters(monitoredRes.data.items);
        setMonitoredTotal(monitoredRes.data.total);
      } else {
        errs.push(monitoredRes.error || "Unable to load monitored routers.");
      }
    }
    if (invRes) {
      if (invRes.ok && invRes.data) setInventoryRouters(invRes.data);
      else errs.push(invRes.error || "Unable to load routers.");
    }
    if (sitesRes) {
      if (sitesRes.ok && sitesRes.data) setSites(sitesRes.data);
      else errs.push(sitesRes.error || "Unable to load network sites.");
    }
    if (sessRes) {
      if (sessRes.ok && sessRes.data) setSessions(sessRes.data);
      else errs.push(sessRes.error || "Unable to load network sessions.");
    }
    if (usageRes) {
      if (usageRes.ok && usageRes.data) setUsageRows(usageRes.data);
      else errs.push(usageRes.error || "Unable to load usage aggregates.");
    }
    if (radRes) {
      if (radRes.ok && radRes.data) setRadiusSummary(radRes.data);
      else errs.push(radRes.error || "Unable to load RADIUS summary.");
    }
    if (incRes && incRes.ok && incRes.data) {
      setOpenIncidents(incRes.data);
    }

    if (errs.length > 0) setError(errs.join(" · "));
  }, [
    canReadOps,
    canReadRouters,
    canReadSites,
    statusFilter,
    siteFilter,
    onlyUnhealthy,
    routerPage,
  ]);

  useEffect(() => {
    let active = true;
    async function init() {
      const [summaryRes, monitoredRes, invRes, sitesRes, sessRes, usageRes, radRes, incRes] =
        await Promise.all([
          canReadOps ? getNetworkFleetSummary() : Promise.resolve(null),
          canReadOps
            ? listMonitoredRouters({
                status: statusFilter !== "ALL" ? statusFilter : undefined,
                site_id: siteFilter !== "ALL" ? siteFilter : undefined,
                only_unhealthy: onlyUnhealthy || undefined,
                limit: ROUTERS_PAGE_SIZE,
                offset: (routerPage - 1) * ROUTERS_PAGE_SIZE,
              })
            : Promise.resolve(null),
          !canReadOps && canReadRouters ? listRouters() : Promise.resolve(null),
          canReadSites ? listNetworkSites() : Promise.resolve(null),
          canReadRouters ? listNetworkSessions(50) : Promise.resolve(null),
          canReadRouters ? listUsageAggregates(50) : Promise.resolve(null),
          canReadOps ? getRadiusOperationalSummary() : Promise.resolve(null),
          canReadOps
            ? listIncidents({ status: "OPEN", limit: 10 }).catch(() => null)
            : Promise.resolve(null),
        ]);
      if (!active) return;
      setLoading(false);
      if (summaryRes?.ok && summaryRes.data) setFleetSummary(summaryRes.data);
      if (monitoredRes?.ok && monitoredRes.data) {
        setMonitoredRouters(monitoredRes.data.items);
        setMonitoredTotal(monitoredRes.data.total);
      }
      if (invRes?.ok && invRes.data) setInventoryRouters(invRes.data);
      if (sitesRes?.ok && sitesRes.data) setSites(sitesRes.data);
      if (sessRes?.ok && sessRes.data) setSessions(sessRes.data);
      if (usageRes?.ok && usageRes.data) setUsageRows(usageRes.data);
      if (radRes?.ok && radRes.data) setRadiusSummary(radRes.data);
      if (incRes?.ok && incRes.data) setOpenIncidents(incRes.data);
      const firstErr =
        (summaryRes && !summaryRes.ok && summaryRes.error) ||
        (monitoredRes && !monitoredRes.ok && monitoredRes.error) ||
        (invRes && !invRes.ok && invRes.error) ||
        (sitesRes && !sitesRes.ok && sitesRes.error) ||
        (sessRes && !sessRes.ok && sessRes.error) ||
        (usageRes && !usageRes.ok && usageRes.error) ||
        (radRes && !radRes.ok && radRes.error) ||
        null;
      if (firstErr) setError(firstErr);
    }
    void init();
    return () => {
      active = false;
    };
  }, [
    canReadOps,
    canReadRouters,
    canReadSites,
    statusFilter,
    siteFilter,
    onlyUnhealthy,
    routerPage,
  ]);

  async function handleAcknowledgeIncident(incidentId: string) {
    if (!canManageIncidents) return;
    setAcknowledgingId(incidentId);
    setError(null);
    const res = await acknowledgeIncident(incidentId);
    setAcknowledgingId(null);
    if (!res.ok) {
      setError(res.error || "Unable to acknowledge incident.");
      return;
    }
    setOpenIncidents((prev) => prev.filter((inc) => inc.id !== incidentId));
    setNotice("Incident acknowledged.");
  }

  async function openRouterDetail(router: { id: string; name: string; nasIdentifier: string }) {
    setSelectedRouter(router);
    setDetailLoading(true);
    setDetailError(null);
    setDiagnostics(null);
    setRouterMetrics([]);
    setHealthCheckOutcome(null);
    setNasSyncOutcome(null);
    setRotateNotice(null);
    setRotateSecret("");

    if (canReadOps) {
      const res = await getRouterDiagnostics(router.id);
      setDetailLoading(false);
      if (!res.ok || !res.data) {
        setDetailError(res.error || "Unable to load router diagnostics.");
        return;
      }
      setDiagnostics(res.data);
    } else if (canReadRouters) {
      const res = await listRouterHealthMetrics(router.id);
      setDetailLoading(false);
      if (!res.ok || !res.data) {
        setDetailError(res.error || "Unable to load router health metrics.");
        return;
      }
      setRouterMetrics(res.data);
    } else {
      setDetailLoading(false);
    }
  }

  async function executeFleetPoll() {
    if (polling) return;
    setPolling(true);
    setPollConfirmOpen(false);
    setError(null);
    const res = await pollTenantRouters({
      batch_size: 20,
      max_routers: 100,
      max_concurrency: 4,
    });
    setPolling(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Fleet health poll failed.");
      return;
    }
    setPollResult(res.data);
    await fetchNetworkData();
  }

  async function executeSingleHealthCheck() {
    if (!selectedRouter || checkingRouter) return;
    setCheckingRouter(true);
    setHealthCheckConfirmOpen(false);
    setDetailError(null);
    const res = await runRouterHealthCheck(selectedRouter.id);
    setCheckingRouter(false);
    if (!res.ok || !res.data) {
      setDetailError(
        res.error ||
          "Health check request failed. A failed probe does not by itself prove the router is offline."
      );
      return;
    }
    setHealthCheckOutcome(res.data);
    await fetchNetworkData();
  }

  async function executeNasSync() {
    if (!selectedRouter || syncingNas) return;
    setSyncingNas(true);
    setNasSyncConfirmOpen(false);
    setDetailError(null);
    const res = await syncRouterNas(selectedRouter.id);
    setSyncingNas(false);
    if (!res.ok || !res.data) {
      setDetailError(res.error || "FreeRADIUS NAS synchronization failed.");
      return;
    }
    setNasSyncOutcome(res.data);
    await fetchNetworkData();
  }

  function handleRotateRequest(event: React.FormEvent) {
    event.preventDefault();
    setDetailError(null);
    setRotateNotice(null);
    if (rotateSecret.length < 8) {
      setDetailError("New secret must be at least 8 characters.");
      return;
    }
    setRotateConfirmOpen(true);
  }

  async function executeRotateCredential() {
    if (!selectedRouter || rotating) return;
    setRotating(true);
    setRotateConfirmOpen(false);
    setDetailError(null);
    const secretPayload = rotateSecret;
    // Immediately clear secret from React state BEFORE awaiting network completion (Safeguard A).
    setRotateSecret("");

    const res = await rotateRouterCredential(selectedRouter.id, {
      credential_type: rotateType,
      username: rotateType === "ROUTER_API" ? rotateUsername.trim() || null : null,
      new_secret: secretPayload,
    });
    setRotating(false);
    if (!res.ok || !res.data) {
      setDetailError(res.error || "Credential rotation failed.");
      return;
    }
    setRotateNotice(
      `${res.data.credential_type} rotated to key version v${res.data.key_version}.`
    );
    await openRouterDetail(selectedRouter);
  }

  async function handleRegisterRouter(event: React.FormEvent) {
    event.preventDefault();
    setRegError(null);

    if (!NAS_ID_RE.test(regNasId.trim())) {
      setRegError("NAS identifier may only contain letters, numbers, ., _, and -.");
      return;
    }
    if (regApiPass.length < 8) {
      setRegError("Router API password must be at least 8 characters.");
      return;
    }
    if (regRadiusSecret.length < 12) {
      setRegError("RADIUS shared secret must be at least 12 characters.");
      return;
    }

    const apiPassVal = regApiPass;
    const radSecretVal = regRadiusSecret;
    // Clear credentials from state immediately on submission (covers both success and failure).
    setRegApiPass("");
    setRegRadiusSecret("");
    setRegSubmitting(true);

    const res = await registerRouter({
      name: regName.trim(),
      vendor: "MIKROTIK",
      site_id: regSiteId || null,
      management_host: regHost.trim(),
      management_port: Number(regPort) || 8729,
      use_tls: regUseTls,
      nas_identifier: regNasId.trim(),
      nas_ip_address: regNasIp.trim() || null,
      coa_port: 3799,
      api_username: regApiUser.trim(),
      api_password: apiPassVal,
      radius_shared_secret: radSecretVal,
    });
    setRegSubmitting(false);

    if (!res.ok || !res.data) {
      setRegError(res.error || "Unable to register router.");
      return;
    }
    setRegOpen(false);
    setRegName("");
    setRegHost("");
    setRegNasId("");
    setRegNasIp("");
    setRegApiUser("");
    setNotice(`Router "${res.data.name}" registered (credentials encrypted at rest).`);
    await fetchNetworkData();
  }

  async function handleCreateSite(event: React.FormEvent) {
    event.preventDefault();
    setSiteError(null);
    if (!SITE_CODE_RE.test(siteCode.trim())) {
      setSiteError("Site code may only contain letters, numbers, _, and -.");
      return;
    }
    setSiteSubmitting(true);
    const res = await createNetworkSite({
      name: siteName.trim(),
      code: siteCode.trim(),
      location_description: siteLocation.trim() || null,
    });
    setSiteSubmitting(false);
    if (!res.ok || !res.data) {
      setSiteError(res.error || "Unable to create network site.");
      return;
    }
    setSiteOpen(false);
    setSiteName("");
    setSiteCode("");
    setSiteLocation("");
    setNotice(`Network site "${res.data.name}" created.`);
    await fetchNetworkData();
  }

  const monitoredColumns: DataTableColumn<MonitoredRouterItem>[] = [
    {
      key: "router",
      header: "Router",
      render: (r) => (
        <div>
          <p className="font-medium text-slate-900">{r.name}</p>
          <p className="font-mono text-xs text-slate-500">
            {r.nas_identifier} · {r.site_name || "Unassigned site"}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => <StatusBadge label={r.status} tone={toneForStatus(r.status)} dot />,
    },
    {
      key: "telemetry",
      header: "CPU / Mem / Latency",
      render: (r) => (
        <span className="font-mono text-xs text-slate-600">
          {r.latest_cpu_load_pct !== null ? `${r.latest_cpu_load_pct}%` : "—"} /{" "}
          {r.latest_memory_used_pct !== null ? `${r.latest_memory_used_pct}%` : "—"} /{" "}
          {r.latest_latency_ms !== null ? `${r.latest_latency_ms}ms` : "—"}
        </span>
      ),
    },
    {
      key: "sessions",
      header: "Sessions",
      align: "right",
      render: (r) => <span className="font-medium text-slate-800">{r.active_sessions}</span>,
    },
    {
      key: "actions",
      header: "Diagnostics",
      align: "right",
      render: (r) => (
        <button
          type="button"
          onClick={() =>
            void openRouterDetail({
              id: r.router_id,
              name: r.name,
              nasIdentifier: r.nas_identifier,
            })
          }
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Inspect
        </button>
      ),
    },
  ];

  const inventoryColumns: DataTableColumn<RouterRecord>[] = [
    {
      key: "router",
      header: "Router",
      render: (r) => (
        <div>
          <p className="font-medium text-slate-900">{r.name}</p>
          <p className="font-mono text-xs text-slate-500">
            {r.management_host}:{r.management_port} · {r.nas_identifier}
          </p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (r) => <StatusBadge label={r.status} tone={toneForStatus(r.status)} dot />,
    },
    {
      key: "creds",
      header: "Active Credentials (Metadata)",
      render: (r) => (
        <span className="text-xs text-slate-600">
          {r.active_credentials.map((c) => `${c.credential_type} v${c.key_version}`).join(", ") ||
            "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Actions",
      align: "right",
      render: (r) => (
        <button
          type="button"
          onClick={() =>
            void openRouterDetail({
              id: r.id,
              name: r.name,
              nasIdentifier: r.nas_identifier,
            })
          }
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Inspect
        </button>
      ),
    },
  ];

  const siteColumns: DataTableColumn<NetworkSite>[] = [
    {
      key: "site",
      header: "Site",
      render: (s) => (
        <div>
          <p className="font-medium text-slate-900">{s.name}</p>
          <p className="font-mono text-xs text-slate-500">{s.code}</p>
        </div>
      ),
    },
    {
      key: "location",
      header: "Location",
      render: (s) => <span className="text-xs text-slate-600">{s.location_description || "—"}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (s) => <StatusBadge label={s.status} tone={toneForStatus(s.status)} dot />,
    },
  ];

  const sessionColumns: DataTableColumn<NetworkSession>[] = [
    {
      key: "user",
      header: "Subscriber / MAC",
      render: (s) => (
        <div>
          <p className="font-mono text-xs font-medium text-slate-900">{s.username}</p>
          <p className="font-mono text-[11px] text-slate-500">{s.mac_address || "—"}</p>
        </div>
      ),
    },
    {
      key: "ip",
      header: "Framed IP / NAS IP",
      render: (s) => (
        <span className="font-mono text-xs text-slate-600">
          {s.framed_ip_address || "—"} ({s.nas_ip_address})
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (s) => <StatusBadge label={s.status} tone={toneForStatus(s.status)} dot />,
    },
    {
      key: "duration",
      header: "Duration",
      align: "right",
      render: (s) => (
        <span className="font-mono text-xs">{formatDuration(s.session_duration_seconds)}</span>
      ),
    },
    {
      key: "traffic",
      header: "Down / Up",
      align: "right",
      render: (s) => (
        <span className="font-mono text-xs text-slate-700">
          {formatBytes(s.output_octets)} / {formatBytes(s.input_octets)}
        </span>
      ),
    },
  ];

  const usageColumns: DataTableColumn<UsageAggregate>[] = [
    {
      key: "date",
      header: "Period Date",
      render: (u) => <span className="font-mono text-xs font-medium">{u.period_date}</span>,
    },
    {
      key: "account",
      header: "Network Account",
      render: (u) => (
        <span className="font-mono text-xs text-slate-600">{u.network_account_id.slice(0, 8)}</span>
      ),
    },
    {
      key: "sessions",
      header: "Sessions",
      align: "right",
      render: (u) => <span className="font-medium">{u.session_count}</span>,
    },
    {
      key: "traffic",
      header: "Total Down / Up",
      align: "right",
      render: (u) => (
        <span className="font-mono text-xs">
          {formatBytes(u.total_output_octets)} / {formatBytes(u.total_input_octets)}
        </span>
      ),
    },
  ];

  return (
    <PermissionGate
      anyOf={[...NETWORK_ROUTE_PERMISSIONS]}
      showForbidden
    >
      <div className="space-y-6">
        <PageHeader
          eyebrow="Network Infrastructure"
          title="Routers, Sites & FreeRADIUS Sessions"
          description="Monitor MikroTik RouterOS fleet health, manage sites, run bounded polls, and inspect RADIUS sessions."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void fetchNetworkData()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Refresh
              </button>
              {canCheckRouters && (
                <button
                  type="button"
                  disabled={polling}
                  onClick={() => setPollConfirmOpen(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-sky-300 bg-sky-50 px-3 py-2 text-xs font-medium text-sky-800 hover:bg-sky-100 disabled:opacity-50"
                >
                  <Activity className="h-3.5 w-3.5" aria-hidden="true" />
                  {polling ? "Polling fleet..." : "Poll Fleet"}
                </button>
              )}
              {canManageRouters && activeTab === "fleet" && (
                <button
                  type="button"
                  onClick={() => {
                    setRegError(null);
                    setRegApiPass("");
                    setRegRadiusSecret("");
                    setRegOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  Register Router
                </button>
              )}
              {canManageSites && activeTab === "sites" && (
                <button
                  type="button"
                  onClick={() => {
                    setSiteError(null);
                    setSiteOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <MapPin className="h-3.5 w-3.5" aria-hidden="true" />
                  New Site
                </button>
              )}
            </div>
          }
        />

        {error && <ErrorBanner message={error} onRetry={() => void fetchNetworkData()} />}
        {notice && (
          <div
            role="status"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
          >
            {notice}
          </div>
        )}

        {/* Bounded Fleet Poll Outcome Summary */}
        {pollResult && (
          <section
            role="status"
            className="rounded-xl border border-sky-200 bg-sky-50/70 p-4 text-xs text-slate-800"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="font-semibold text-slate-900">
                Fleet Poll Sweep Completed ({pollResult.polled} of {pollResult.total_eligible}{" "}
                eligible polled)
              </p>
              <button
                type="button"
                onClick={() => setPollResult(null)}
                className="text-xs font-medium text-sky-700 hover:underline"
              >
                Dismiss
              </button>
            </div>
            <div className="mt-2 flex flex-wrap gap-3">
              <StatusBadge label={`Online: ${pollResult.online}`} tone="success" />
              <StatusBadge label={`Degraded: ${pollResult.degraded}`} tone="warning" />
              <StatusBadge label={`Offline: ${pollResult.offline}`} tone="danger" />
              <StatusBadge
                label={`Skipped: ${pollResult.skipped_in_progress + pollResult.skipped_lock_unavailable}`}
                tone="neutral"
              />
              <StatusBadge label={`Errors: ${pollResult.errors}`} tone="danger" />
            </div>
          </section>
        )}

        {/* Tabs */}
        <div role="tablist" aria-label="Network sections" className="flex flex-wrap gap-2 border-b border-slate-200">
          {(canReadOps || canReadRouters) && (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "fleet"}
              onClick={() => setActiveTab("fleet")}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === "fleet"
                  ? "border-sky-600 text-sky-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              Fleet & Routers
            </button>
          )}
          {canReadSites && (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "sites"}
              onClick={() => setActiveTab("sites")}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === "sites"
                  ? "border-sky-600 text-sky-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              Network Sites ({sites.length})
            </button>
          )}
          {canReadRouters && (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "sessions"}
              onClick={() => setActiveTab("sessions")}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === "sessions"
                  ? "border-sky-600 text-sky-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              Sessions & Usage ({sessions.length})
            </button>
          )}
        </div>

        {/* Fleet & Routers Tab */}
        {activeTab === "fleet" && (
          <div className="space-y-6">
            {canReadOps && fleetSummary && (
              <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <KpiCard
                  title="Fleet Status"
                  value={fleetSummary.overall_status}
                  subtitle={`${fleetSummary.online_routers} online / ${fleetSummary.total_routers} total`}
                  badge={{
                    label: `${fleetSummary.offline_routers} offline`,
                    tone: fleetSummary.offline_routers > 0 ? "danger" : "success",
                  }}
                  icon={<Radio className="h-4 w-4" aria-hidden="true" />}
                />
                <KpiCard
                  title="Active Sessions"
                  value={fleetSummary.active_sessions}
                  subtitle={`${fleetSummary.suspected_stale_sessions} suspected stale`}
                  icon={<Wifi className="h-4 w-4" aria-hidden="true" />}
                />
                <KpiCard
                  title="CoA ACK Rate"
                  value={
                    fleetSummary.coa_summary.ack_rate_pct !== null
                      ? `${fleetSummary.coa_summary.ack_rate_pct}%`
                      : "—"
                  }
                  subtitle={`${fleetSummary.coa_summary.total_attempts} attempts (${fleetSummary.coa_summary.window_hours}h)`}
                  icon={<Activity className="h-4 w-4" aria-hidden="true" />}
                />
                <KpiCard
                  title="Resource Pressure"
                  value={fleetSummary.resource_pressure_routers}
                  subtitle={`${fleetSummary.stale_health_check_routers} stale health checks`}
                  icon={<Server className="h-4 w-4" aria-hidden="true" />}
                />
              </section>
            )}

            {canReadOps && (
              <NocOverviewPanel
                fleetSummary={fleetSummary}
                monitoredRouters={monitoredRouters}
                openIncidents={openIncidents}
                canManageIncidents={canManageIncidents}
                acknowledgingId={acknowledgingId}
                onAcknowledgeIncident={(id) => void handleAcknowledgeIncident(id)}
                onInspectRouter={(r) =>
                  void openRouterDetail({
                    id: r.router_id,
                    name: r.name,
                    nasIdentifier: r.nas_identifier,
                  })
                }
              />
            )}

            {canReadOps ? (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border-subtle bg-surface-card p-3 shadow-xs">
                  <div className="flex flex-wrap items-center gap-3">
                    <select
                      aria-label="Filter routers by status"
                      value={statusFilter}
                      onChange={(e) => {
                        setStatusFilter(e.target.value);
                        setRouterPage(1);
                      }}
                      className="rounded-lg border border-border-strong bg-surface-card px-3 py-1.5 text-sm text-ink-primary"
                    >
                      <option value="ALL">All statuses</option>
                      <option value="ONLINE">Online</option>
                      <option value="DEGRADED">Degraded</option>
                      <option value="OFFLINE">Offline</option>
                      <option value="MAINTENANCE">Maintenance</option>
                      <option value="REGISTERED">Registered</option>
                    </select>

                    {sites.length > 0 && (
                      <select
                        aria-label="Filter routers by site"
                        value={siteFilter}
                        onChange={(e) => {
                          setSiteFilter(e.target.value);
                          setRouterPage(1);
                        }}
                        className="rounded-lg border border-border-strong bg-surface-card px-3 py-1.5 text-sm text-ink-primary"
                      >
                        <option value="ALL">All sites</option>
                        {sites.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.name}
                          </option>
                        ))}
                      </select>
                    )}

                    <label className="inline-flex items-center gap-2 text-sm text-ink-secondary">
                      <input
                        type="checkbox"
                        checked={onlyUnhealthy}
                        onChange={(e) => {
                          setOnlyUnhealthy(e.target.checked);
                          setRouterPage(1);
                        }}
                        className="rounded border-border-strong"
                      />
                      Only unhealthy
                    </label>
                  </div>

                  <ViewModeToggle
                    value={routerViewMode}
                    onChange={setRouterViewMode}
                    label="Router display mode"
                  />
                </div>

                {routerViewMode === "cards" ? (
                  <MonitoredRouterCardGrid
                    routers={monitoredRouters}
                    loading={loading}
                    pagination={{
                      page: routerPage,
                      pageSize: ROUTERS_PAGE_SIZE,
                      totalItems: monitoredTotal,
                      onPageChange: setRouterPage,
                    }}
                    onInspect={(r) =>
                      void openRouterDetail({
                        id: r.router_id,
                        name: r.name,
                        nasIdentifier: r.nas_identifier,
                      })
                    }
                  />
                ) : (
                  <DataTable
                    columns={monitoredColumns}
                    rows={monitoredRouters}
                    rowKey={(r) => r.router_id}
                    loading={loading}
                    emptyTitle="No monitored routers"
                    emptyDescription="No routers match the active filter criteria."
                    pagination={{
                      page: routerPage,
                      pageSize: ROUTERS_PAGE_SIZE,
                      totalItems: monitoredTotal,
                      onPageChange: setRouterPage,
                    }}
                    caption="Monitored MikroTik routers"
                  />
                )}
              </div>
            ) : (
              <div className="space-y-4">
                <div className="flex justify-end">
                  <ViewModeToggle
                    value={routerViewMode}
                    onChange={setRouterViewMode}
                    label="Router display mode"
                  />
                </div>
                {routerViewMode === "cards" ? (
                  <InventoryRouterCardGrid
                    routers={inventoryRouters}
                    loading={loading}
                    onInspect={(r) =>
                      void openRouterDetail({
                        id: r.id,
                        name: r.name,
                        nasIdentifier: r.nas_identifier,
                      })
                    }
                  />
                ) : (
                  <DataTable
                    columns={inventoryColumns}
                    rows={inventoryRouters}
                    rowKey={(r) => r.id}
                    loading={loading}
                    emptyTitle="No routers registered"
                    emptyDescription="Register a MikroTik RouterOS device to manage credentials and FreeRADIUS NAS sync."
                    caption="Router inventory"
                  />
                )}
              </div>
            )}
          </div>
        )}

        {/* Network Sites Tab */}
        {activeTab === "sites" && canReadSites && (
          <DataTable
            columns={siteColumns}
            rows={sites}
            rowKey={(s) => s.id}
            loading={loading}
            emptyTitle="No network sites"
            emptyDescription="Create network sites to group routers by POP or tower location."
            caption="Network sites"
          />
        )}

        {/* Sessions & Usage Tab (strictly requires network.routers.read!) */}
        {activeTab === "sessions" && canReadRouters && (
          <div className="space-y-6">
            {canReadOps && radiusSummary && (
              <section className="grid gap-4 sm:grid-cols-3">
                <KpiCard
                  title="NAS Synchronized"
                  value={`${radiusSummary.nas_synchronized_routers}/${radiusSummary.total_non_maintenance_routers}`}
                  subtitle="Non-maintenance routers synced to FreeRADIUS"
                  icon={<ShieldCheck className="h-4 w-4" aria-hidden="true" />}
                />
                <KpiCard
                  title="Accounting Receipts"
                  value={radiusSummary.accounting_receipts_in_window}
                  subtitle={`Last ${radiusSummary.window_hours}h window`}
                  icon={<Activity className="h-4 w-4" aria-hidden="true" />}
                />
                <KpiCard
                  title="Open Accounting Anomalies"
                  value={radiusSummary.open_accounting_anomalies}
                  subtitle={`CoA attempts: ${radiusSummary.coa_summary.total_attempts}`}
                  icon={<Radio className="h-4 w-4" aria-hidden="true" />}
                />
              </section>
            )}

            <section className="space-y-2">
              <h2 className="text-base font-semibold text-slate-900">
                Active & Recent Network Sessions (Limit 50)
              </h2>
              <DataTable
                columns={sessionColumns}
                rows={sessions}
                rowKey={(s) => s.id}
                loading={loading}
                emptyTitle="No network sessions"
                emptyDescription="Active and recent FreeRADIUS subscriber sessions appear here."
                caption="FreeRADIUS network sessions"
              />
            </section>

            <section className="space-y-2">
              <h2 className="text-base font-semibold text-slate-900">
                Daily Usage Aggregates (Limit 50)
              </h2>
              <DataTable
                columns={usageColumns}
                rows={usageRows}
                rowKey={(u) => u.id}
                loading={loading}
                emptyTitle="No usage aggregates"
                emptyDescription="Historical daily subscriber bandwidth usage appears here."
                caption="Daily subscriber usage aggregates"
              />
            </section>
          </div>
        )}

        {/* Fleet Poll Confirmation Dialog */}
        <ConfirmDialog
          open={pollConfirmOpen}
          title="Run bounded fleet health poll?"
          description="Polls up to 100 eligible routers (batch size 20, max concurrency 4) outside database transactions. Maintenance routers are skipped."
          confirmLabel="Start fleet poll"
          variant="primary"
          loading={polling}
          onConfirm={() => void executeFleetPoll()}
          onCancel={() => setPollConfirmOpen(false)}
        />

        {/* Router Detail / Diagnostics / Rotate / NAS Sync Modal */}
        <Modal
          open={
            selectedRouter !== null &&
            !healthCheckConfirmOpen &&
            !nasSyncConfirmOpen &&
            !rotateConfirmOpen
          }
          title={selectedRouter?.name || "Router details"}
          description={selectedRouter ? `NAS Identifier: ${selectedRouter.nasIdentifier}` : undefined}
          onClose={() => {
            setRotateSecret("");
            setSelectedRouter(null);
          }}
          maxWidthClass="max-w-2xl"
        >
          {detailError && <ErrorBanner message={detailError} className="mb-4" />}
          {rotateNotice && (
            <div
              role="status"
              className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900"
            >
              {rotateNotice}
            </div>
          )}
          {healthCheckOutcome && (
            <div
              role="status"
              className="mb-4 rounded-xl border border-sky-200 bg-sky-50 p-3 text-xs text-slate-800"
            >
              Health check returned <span className="font-semibold">{healthCheckOutcome.status}</span>
              {healthCheckOutcome.latency_ms !== null
                ? ` (${healthCheckOutcome.latency_ms} ms)`
                : ""}
              {healthCheckOutcome.error_message ? ` — ${healthCheckOutcome.error_message}` : ""}
            </div>
          )}
          {nasSyncOutcome && (
            <div
              role="status"
              className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900"
            >
              FreeRADIUS NAS synced: ID #{nasSyncOutcome.nas_id} · {nasSyncOutcome.nasname} (
              {nasSyncOutcome.shortname})
            </div>
          )}

          {/* Action Buttons */}
          <div className="mb-5 flex flex-wrap gap-2">
            {canCheckRouters && (
              <button
                type="button"
                disabled={checkingRouter}
                onClick={() => setHealthCheckConfirmOpen(true)}
                className="rounded-lg border border-sky-300 bg-sky-50 px-3 py-1.5 text-xs font-medium text-sky-800 hover:bg-sky-100 disabled:opacity-50"
              >
                {checkingRouter ? "Checking..." : "Run Health Check"}
              </button>
            )}
            {canManageRouters && (
              <button
                type="button"
                disabled={syncingNas}
                onClick={() => setNasSyncConfirmOpen(true)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                {syncingNas ? "Syncing NAS..." : "Sync FreeRADIUS NAS"}
              </button>
            )}
          </div>

          {detailLoading ? (
            <p className="py-4 text-xs text-slate-500">Loading router diagnostics...</p>
          ) : (
            <div className="space-y-5">
              {diagnostics && (
                <section className="space-y-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge
                      label={diagnostics.status}
                      tone={toneForStatus(diagnostics.status)}
                      dot
                    />
                    <StatusBadge
                      label={
                        diagnostics.credential_readiness.nas_synchronized
                          ? "NAS Synced"
                          : "NAS Unsynced"
                      }
                      tone={
                        diagnostics.credential_readiness.nas_synchronized ? "success" : "warning"
                      }
                    />
                    {diagnostics.reboot_detected && (
                      <StatusBadge label="Reboot Detected" tone="warning" />
                    )}
                  </div>
                  <p className="text-slate-600">
                    Credential metadata: API{" "}
                    {diagnostics.credential_readiness.has_api_credential
                      ? `v${diagnostics.credential_readiness.api_key_version}`
                      : "missing"}{" "}
                    · RADIUS NAS{" "}
                    {diagnostics.credential_readiness.has_radius_nas_secret
                      ? `v${diagnostics.credential_readiness.radius_secret_key_version}`
                      : "missing"}
                  </p>
                  <p className="text-slate-600">
                    Active sessions: {diagnostics.active_sessions} · Avg latency:{" "}
                    {diagnostics.avg_latency_ms !== null ? `${diagnostics.avg_latency_ms} ms` : "—"}
                  </p>
                </section>
              )}

              {!diagnostics && routerMetrics.length > 0 && (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold text-slate-900">
                    Recent Health Metrics ({routerMetrics.length})
                  </h3>
                  <div className="divide-y divide-slate-100 rounded-lg border border-slate-200 text-xs">
                    {routerMetrics.slice(0, 5).map((m) => (
                      <div key={m.id} className="flex items-center justify-between px-3 py-2">
                        <StatusBadge label={m.status} tone={toneForStatus(m.status)} />
                        <span className="font-mono text-slate-600">
                          {m.latency_ms !== null ? `${m.latency_ms} ms` : "—"} ·{" "}
                          {new Date(m.checked_at).toLocaleString()}
                        </span>
                      </div>
                    ))}
                  </div>
                </section>
              )}

              {/* Credential Rotation Form (network.routers.manage only) */}
              {canManageRouters && (
                <form
                  onSubmit={handleRotateRequest}
                  className="space-y-3 border-t border-slate-100 pt-4"
                >
                  <div className="flex items-center gap-1.5">
                    <KeyRound className="h-4 w-4 text-slate-500" aria-hidden="true" />
                    <h3 className="text-xs font-semibold text-slate-900">
                      Rotate Router Credential
                    </h3>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label htmlFor="rot-type" className="block text-xs font-medium text-slate-700">
                        Credential type
                      </label>
                      <select
                        id="rot-type"
                        value={rotateType}
                        onChange={(e) =>
                          setRotateType(e.target.value as "ROUTER_API" | "RADIUS_NAS_SECRET")
                        }
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                      >
                        <option value="ROUTER_API">Router API Password</option>
                        <option value="RADIUS_NAS_SECRET">RADIUS NAS Shared Secret</option>
                      </select>
                    </div>
                    {rotateType === "ROUTER_API" && (
                      <div>
                        <label
                          htmlFor="rot-user"
                          className="block text-xs font-medium text-slate-700"
                        >
                          API username (optional)
                        </label>
                        <input
                          id="rot-user"
                          type="text"
                          value={rotateUsername}
                          onChange={(e) => setRotateUsername(e.target.value)}
                          className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                        />
                      </div>
                    )}
                  </div>
                  <div>
                    <label htmlFor="rot-secret" className="block text-xs font-medium text-slate-700">
                      New secret (min 8 chars; cleared immediately after submission)
                    </label>
                    <input
                      id="rot-secret"
                      type="password"
                      required
                      minLength={8}
                      value={rotateSecret}
                      onChange={(e) => setRotateSecret(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                    />
                  </div>
                  <div className="flex justify-end">
                    <button
                      type="submit"
                      disabled={rotating}
                      className="rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      {rotating ? "Rotating..." : "Continue to rotation confirmation"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}
        </Modal>

        <ConfirmDialog
          open={healthCheckConfirmOpen}
          title="Run single-router health check?"
          description={`Probe ${selectedRouter?.name || "router"} now via MikroTik RouterOS API?`}
          confirmLabel="Run health check"
          variant="primary"
          loading={checkingRouter}
          onConfirm={() => void executeSingleHealthCheck()}
          onCancel={() => setHealthCheckConfirmOpen(false)}
        />

        <ConfirmDialog
          open={nasSyncConfirmOpen}
          title="Sync router to FreeRADIUS NAS?"
          description={`Synchronize router "${selectedRouter?.name || ""}" (NAS ID: ${selectedRouter?.nasIdentifier || ""}) into FreeRADIUS NAS configuration?`}
          confirmLabel="Sync NAS"
          variant="primary"
          loading={syncingNas}
          onConfirm={() => void executeNasSync()}
          onCancel={() => setNasSyncConfirmOpen(false)}
        />

        <ConfirmDialog
          open={rotateConfirmOpen}
          title="Rotate router credential?"
          description={`Rotate ${rotateType} for router "${selectedRouter?.name || ""}"? The previous secret version will be deactivated.`}
          confirmLabel="Rotate credential"
          variant="danger"
          loading={rotating}
          onConfirm={() => void executeRotateCredential()}
          onCancel={() => setRotateConfirmOpen(false)}
        />

        {/* Register Router Modal */}
        <Modal
          open={regOpen}
          title="Register MikroTik Router"
          description="Credentials are encrypted server-side with AES-256-GCM and cleared from memory immediately on submit."
          onClose={() => {
            setRegApiPass("");
            setRegRadiusSecret("");
            setRegOpen(false);
          }}
          disabled={regSubmitting}
        >
          {regError && <ErrorBanner message={regError} className="mb-4" />}
          <form onSubmit={handleRegisterRouter} className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="reg-name" className="block text-xs font-medium text-slate-700">
                  Router name
                </label>
                <input
                  id="reg-name"
                  type="text"
                  required
                  minLength={2}
                  value={regName}
                  onChange={(e) => setRegName(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
              <div>
                <label htmlFor="reg-nas-id" className="block text-xs font-medium text-slate-700">
                  NAS identifier
                </label>
                <input
                  id="reg-nas-id"
                  type="text"
                  required
                  minLength={3}
                  value={regNasId}
                  onChange={(e) => setRegNasId(e.target.value)}
                  placeholder="nas-westlands-01"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 font-mono text-sm"
                />
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="sm:col-span-2">
                <label htmlFor="reg-host" className="block text-xs font-medium text-slate-700">
                  Management host
                </label>
                <input
                  id="reg-host"
                  type="text"
                  required
                  value={regHost}
                  onChange={(e) => setRegHost(e.target.value)}
                  placeholder="10.10.0.1"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 font-mono text-sm"
                />
              </div>
              <div>
                <label htmlFor="reg-port" className="block text-xs font-medium text-slate-700">
                  API port
                </label>
                <input
                  id="reg-port"
                  type="number"
                  min={1}
                  max={65535}
                  value={regPort}
                  onChange={(e) => setRegPort(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="reg-nas-ip" className="block text-xs font-medium text-slate-700">
                  NAS IP address (optional)
                </label>
                <input
                  id="reg-nas-ip"
                  type="text"
                  value={regNasIp}
                  onChange={(e) => setRegNasIp(e.target.value)}
                  placeholder="10.10.0.1"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 font-mono text-sm"
                />
              </div>
              {sites.length > 0 && (
                <div>
                  <label htmlFor="reg-site" className="block text-xs font-medium text-slate-700">
                    Network site (optional)
                  </label>
                  <select
                    id="reg-site"
                    value={regSiteId}
                    onChange={(e) => setRegSiteId(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                  >
                    <option value="">Unassigned</option>
                    {sites.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            <label className="inline-flex items-center gap-2 text-xs text-slate-700">
              <input
                type="checkbox"
                checked={regUseTls}
                onChange={(e) => setRegUseTls(e.target.checked)}
              />
              Require TLS for RouterOS API
            </label>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="reg-api-user" className="block text-xs font-medium text-slate-700">
                  API username
                </label>
                <input
                  id="reg-api-user"
                  type="text"
                  required
                  minLength={2}
                  value={regApiUser}
                  onChange={(e) => setRegApiUser(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
              <div>
                <label htmlFor="reg-api-pass" className="block text-xs font-medium text-slate-700">
                  API password (min 8 chars)
                </label>
                <input
                  id="reg-api-pass"
                  type="password"
                  required
                  minLength={8}
                  value={regApiPass}
                  onChange={(e) => setRegApiPass(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
                />
              </div>
            </div>

            <div>
              <label htmlFor="reg-rad-sec" className="block text-xs font-medium text-slate-700">
                RADIUS shared secret (min 12 chars)
              </label>
              <input
                id="reg-rad-sec"
                type="password"
                required
                minLength={12}
                value={regRadiusSecret}
                onChange={(e) => setRegRadiusSecret(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => {
                  setRegApiPass("");
                  setRegRadiusSecret("");
                  setRegOpen(false);
                }}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={regSubmitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {regSubmitting ? "Registering..." : "Register router"}
              </button>
            </div>
          </form>
        </Modal>

        {/* Create Site Modal */}
        <Modal
          open={siteOpen}
          title="New Network Site"
          onClose={() => setSiteOpen(false)}
          disabled={siteSubmitting}
        >
          {siteError && <ErrorBanner message={siteError} className="mb-4" />}
          <form onSubmit={handleCreateSite} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="site-name" className="block text-sm font-medium text-slate-700">
                  Site name
                </label>
                <input
                  id="site-name"
                  type="text"
                  required
                  minLength={2}
                  value={siteName}
                  onChange={(e) => setSiteName(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="site-code" className="block text-sm font-medium text-slate-700">
                  Site code
                </label>
                <input
                  id="site-code"
                  type="text"
                  required
                  minLength={2}
                  value={siteCode}
                  onChange={(e) => setSiteCode(e.target.value)}
                  placeholder="NBO-WEST"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
            </div>
            <div>
              <label htmlFor="site-loc" className="block text-sm font-medium text-slate-700">
                Location description (optional)
              </label>
              <input
                id="site-loc"
                type="text"
                value={siteLocation}
                onChange={(e) => setSiteLocation(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setSiteOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={siteSubmitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {siteSubmitting ? "Creating..." : "Create site"}
              </button>
            </div>
          </form>
        </Modal>
      </div>
    </PermissionGate>
  );
}
