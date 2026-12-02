import type {
  MonitoredRouterItem,
  NetworkFleetSummary,
  OperationalIncident,
} from "@wiflow/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { NocOverviewPanel } from "./NocOverviewPanel";
import { MonitoredRouterCardGrid } from "./RouterCardGrid";

const SAMPLE_ROUTER_FULL: MonitoredRouterItem = {
  router_id: "r-1",
  name: "Westlands-CCR2004",
  vendor: "MIKROTIK",
  site_id: "site-1",
  site_name: "Westlands POP",
  nas_identifier: "nas-west-01",
  status: "ONLINE",
  is_unhealthy: false,
  health_check_stale: false,
  last_seen_at: "2026-12-01T10:00:00Z",
  last_health_check_at: "2026-12-01T10:00:00Z",
  last_health_error: null,
  latest_latency_ms: 12,
  latest_cpu_load_pct: 38,
  latest_memory_used_pct: 62,
  latest_uptime_seconds: 172800,
  cpu_pressure: false,
  memory_pressure: false,
  latency_pressure: false,
  active_sessions: 45,
  suspected_stale_sessions: 0,
  open_accounting_anomalies: 0,
  coa_attempts_in_window: 5,
  coa_failures_in_window: 0,
};

const SAMPLE_ROUTER_MISSING_TELEMETRY: MonitoredRouterItem = {
  ...SAMPLE_ROUTER_FULL,
  router_id: "r-2",
  name: "Kilimani-Edge",
  nas_identifier: "nas-kili-02",
  status: "OFFLINE",
  is_unhealthy: true,
  last_seen_at: null,
  latest_latency_ms: null,
  latest_cpu_load_pct: null,
  latest_memory_used_pct: null,
  latest_uptime_seconds: null,
  active_sessions: 0,
};

const SAMPLE_SUMMARY: NetworkFleetSummary = {
  tenant_id: "t-1",
  evaluated_at: "2026-12-01T10:00:00Z",
  overall_status: "DEGRADED",
  total_routers: 2,
  online_routers: 1,
  degraded_routers: 0,
  offline_routers: 1,
  registered_routers: 0,
  maintenance_routers: 0,
  stale_health_check_routers: 1,
  resource_pressure_routers: 0,
  active_sessions: 45,
  suspected_stale_sessions: 0,
  suspected_stale_session_threshold_seconds: 900,
  open_accounting_anomalies: 0,
  coa_summary: {
    window_hours: 24,
    window_start: "2026-11-30T10:00:00Z",
    window_end: "2026-12-01T10:00:00Z",
    total_attempts: 5,
    acked: 5,
    naked: 0,
    timed_out: 0,
    network_blocked: 0,
    error: 0,
    ack_rate_pct: 100,
    avg_latency_ms: 18,
  },
  sites: [
    {
      site_id: "site-1",
      site_name: "Westlands POP",
      site_code: "WST",
      site_status: "ACTIVE",
      total_routers: 2,
      online: 1,
      degraded: 0,
      offline: 1,
      registered: 0,
      maintenance: 0,
      stale_health_checks: 1,
    },
  ],
};

const OPEN_INCIDENT: OperationalIncident = {
  id: "inc-1",
  scope: "TENANT",
  tenant_id: "t-1",
  dedup_key: "router_offline:r-2",
  source_subsystem: "NETWORK",
  category: "ROUTER_OFFLINE",
  resource_type: "router",
  resource_id: "r-2",
  severity: "CRITICAL",
  status: "OPEN",
  title: "Kilimani-Edge unreachable",
  summary: "Missed 3 consecutive health checks",
  evidence_json: {},
  occurrence_count: 3,
  first_detected_at: "2026-12-01T09:50:00Z",
  last_seen_at: "2026-12-01T09:59:00Z",
  clear_observation_count: 0,
  last_clear_observed_at: null,
  ack_sla_due_at: null,
  resolve_sla_due_at: null,
  escalation_level: 0,
  acknowledged_at: null,
  acknowledged_by_user_id: null,
  assigned_to_user_id: null,
  resolved_at: null,
  resolved_by_user_id: null,
  resolution_notes: null,
  closed_at: null,
  closed_by_user_id: null,
  suppressed_until: null,
  parent_incident_id: null,
  created_at: "2026-12-01T09:50:00Z",
  updated_at: "2026-12-01T09:59:00Z",
};

describe("M14.4 NOC Overview & MikroTik Router Cards", () => {
  it("renders open NOC alerts with permission-gated Acknowledge and clickable Site->Router topology", async () => {
    const user = userEvent.setup();
    const onAck = vi.fn();
    const onInspect = vi.fn();

    const { rerender } = render(
      <NocOverviewPanel
        fleetSummary={SAMPLE_SUMMARY}
        monitoredRouters={[SAMPLE_ROUTER_FULL, SAMPLE_ROUTER_MISSING_TELEMETRY]}
        openIncidents={[OPEN_INCIDENT]}
        canManageIncidents={false}
        acknowledgingId={null}
        onAcknowledgeIncident={onAck}
        onInspectRouter={onInspect}
      />
    );

    expect(screen.getByRole("alert")).toHaveTextContent(
      "[CRITICAL] Kilimani-Edge unreachable"
    );
    expect(
      screen.queryByRole("button", { name: /Acknowledge/i })
    ).not.toBeInTheDocument();

    // Clicking a router node in topology invokes onInspectRouter
    await user.click(screen.getByRole("button", { name: /Westlands-CCR2004/i }));
    expect(onInspect).toHaveBeenCalledWith(SAMPLE_ROUTER_FULL);

    // With ops.incidents.manage permission, Acknowledge button appears and triggers callback
    rerender(
      <NocOverviewPanel
        fleetSummary={SAMPLE_SUMMARY}
        monitoredRouters={[SAMPLE_ROUTER_FULL]}
        openIncidents={[OPEN_INCIDENT]}
        canManageIncidents
        acknowledgingId={null}
        onAcknowledgeIncident={onAck}
        onInspectRouter={onInspect}
      />
    );
    await user.click(screen.getByRole("button", { name: /Acknowledge/i }));
    expect(onAck).toHaveBeenCalledWith("inc-1");
  });

  it("renders MikroTik Router Cards distinguishing missing telemetry (N/A) from 0%", async () => {
    const user = userEvent.setup();
    const onInspect = vi.fn();

    render(
      <MonitoredRouterCardGrid
        routers={[SAMPLE_ROUTER_FULL, SAMPLE_ROUTER_MISSING_TELEMETRY]}
        loading={false}
        onInspect={onInspect}
      />
    );

    expect(screen.getByText("Westlands-CCR2004")).toBeInTheDocument();
    expect(screen.getByText("38%")).toBeInTheDocument();
    expect(screen.getByText("62%")).toBeInTheDocument();
    expect(screen.getByText("12 ms")).toBeInTheDocument();
    expect(screen.getByText("2d 0h")).toBeInTheDocument();

    // Missing telemetry router renders N/A and Never seen, never fabricated 0%
    expect(screen.getByText("Kilimani-Edge")).toBeInTheDocument();
    expect(screen.getAllByText("N/A").length).toBe(2);
    expect(screen.getByText("Never seen")).toBeInTheDocument();

    const diagBtns = screen.getAllByRole("button", { name: /Diagnostics/i });
    await user.click(diagBtns[0]);
    expect(onInspect).toHaveBeenCalledWith(SAMPLE_ROUTER_FULL);
  });
});
