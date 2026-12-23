import type {
  AlertChannel,
  AuthState,
  IncidentEvent,
  IncidentNotification,
  OperationalIncident,
} from "@wiflow/types";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import IncidentsPage from "./page";

const mockUseAuth = vi.fn();
const mockListIncidents = vi.fn();
const mockListIncidentEvents = vi.fn();
const mockAcknowledgeIncident = vi.fn();
const mockInvestigateIncident = vi.fn();
const mockSuppressIncident = vi.fn();
const mockUnsuppressIncident = vi.fn();
const mockResolveIncident = vi.fn();
const mockReopenIncident = vi.fn();
const mockCloseIncident = vi.fn();
const mockAddIncidentComment = vi.fn();
const mockSuppressScopedIncidents = vi.fn();
const mockListAlertChannels = vi.fn();
const mockCreateAlertChannel = vi.fn();
const mockUpdateAlertChannel = vi.fn();
const mockListInAppInbox = vi.fn();
const mockMarkInAppNotificationRead = vi.fn();
const mockListIncidentNotifications = vi.fn();

vi.mock("@/context/auth-context", () => ({
  useAuth: () => mockUseAuth(),
}));

vi.mock("@/lib/api/incidents", () => ({
  listIncidents: (params?: unknown) => mockListIncidents(params),
  listIncidentEvents: (id: string, params?: unknown) => mockListIncidentEvents(id, params),
  acknowledgeIncident: (id: string, reason?: string | null) => mockAcknowledgeIncident(id, reason),
  investigateIncident: (id: string, payload?: unknown) => mockInvestigateIncident(id, payload),
  suppressIncident: (id: string, payload: unknown) => mockSuppressIncident(id, payload),
  unsuppressIncident: (id: string, reason: string) => mockUnsuppressIncident(id, reason),
  resolveIncident: (id: string, reason: string) => mockResolveIncident(id, reason),
  reopenIncident: (id: string, reason: string) => mockReopenIncident(id, reason),
  closeIncident: (id: string, reason: string) => mockCloseIncident(id, reason),
  addIncidentComment: (id: string, comment: string) => mockAddIncidentComment(id, comment),
  suppressScopedIncidents: (payload: unknown) => mockSuppressScopedIncidents(payload),
  listAlertChannels: (params?: unknown) => mockListAlertChannels(params),
  createAlertChannel: (payload: unknown) => mockCreateAlertChannel(payload),
  updateAlertChannel: (id: string, payload: unknown) => mockUpdateAlertChannel(id, payload),
  listInAppInbox: (params?: unknown) => mockListInAppInbox(params),
  markInAppNotificationRead: (id: string) => mockMarkInAppNotificationRead(id),
  listIncidentNotifications: (params?: unknown) => mockListIncidentNotifications(params),
}));

const INCIDENT_OPEN: OperationalIncident = {
  id: "inc-11111111-aaaa",
  scope: "TENANT",
  tenant_id: "t-1",
  dedup_key: "network:router:r-1",
  source_subsystem: "NETWORK",
  category: "ROUTER_OFFLINE",
  resource_type: "router",
  resource_id: "r-11111111-bbbb",
  severity: "HIGH",
  status: "OPEN",
  title: "Core Router R1 unreachable",
  summary: "Consecutive MikroTik API health probes timed out.",
  evidence_json: { consecutive_failures: 3 },
  occurrence_count: 3,
  first_detected_at: "2026-11-28T10:00:00Z",
  last_seen_at: "2026-11-28T10:10:00Z",
  clear_observation_count: 0,
  last_clear_observed_at: null,
  ack_sla_due_at: "2026-11-28T10:30:00Z",
  resolve_sla_due_at: "2026-11-28T18:00:00Z",
  escalation_level: 1,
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
  created_at: "2026-11-28T10:00:00Z",
  updated_at: "2026-11-28T10:10:00Z",
};

const INCIDENT_EVENT: IncidentEvent = {
  id: "ev-11111111-cccc",
  scope: "TENANT",
  tenant_id: "t-1",
  incident_id: INCIDENT_OPEN.id,
  event_type: "DETECTED",
  status_before: null,
  status_after: "OPEN",
  actor_type: "SYSTEM_WORKER",
  actor_user_id: null,
  reason: null,
  details_json: {},
  request_id: null,
  created_at: "2026-11-28T10:00:00Z",
};

const WEBHOOK_CHANNEL: AlertChannel = {
  id: "ch-11111111-dddd",
  scope: "TENANT",
  tenant_id: "t-1",
  name: "Primary Ops Webhook",
  channel_type: "WEBHOOK",
  is_enabled: true,
  min_severity: "HIGH",
  subsystems_json: [],
  config_json: { url: "https://alerts.example.com/hook" },
  has_secret: true,
  secret_key_version: 1,
  secret_purpose: "WEBHOOK_HMAC_SECRET",
  created_by_user_id: "u-1",
  created_at: "2026-11-28T09:00:00Z",
  updated_at: "2026-11-28T09:00:00Z",
};

const INBOX_NOTIF: IncidentNotification = {
  id: "notif-11111111-eeee",
  scope: "TENANT",
  tenant_id: "t-1",
  incident_id: INCIDENT_OPEN.id,
  channel_id: "ch-inapp-1",
  event_type: "ESCALATED",
  idempotency_key: "idem-1",
  status: "SENT",
  payload_json: { title: "Core Router R1 unreachable" },
  attempts: 1,
  max_attempts: 5,
  next_attempt_at: "2026-11-28T10:05:00Z",
  delivery_epoch: 1,
  last_http_status: 200,
  last_error: null,
  sent_at: "2026-11-28T10:05:00Z",
  read_at: null,
  read_by_user_id: null,
  created_at: "2026-11-28T10:05:00Z",
  updated_at: "2026-11-28T10:05:00Z",
};

function makeAuth(permissions: string[]) {
  const auth: AuthState = {
    user: {
      id: "u-1",
      email: "noc@isp.example",
      full_name: "NOC Lead",
      is_active: true,
      is_platform_admin: false,
      email_verified: true,
    },
    session_id: "sess-1",
    active_tenant_id: "t-1",
    active_membership_id: "mem-1",
    permissions,
    memberships: [
      {
        membership_id: "mem-1",
        tenant_id: "t-1",
        tenant_name: "Acme Fiber",
        tenant_slug: "acme",
        status: "ACTIVE",
        roles: ["isp_owner"],
      },
    ],
  };
  return {
    status: "authenticated" as const,
    auth,
    error: null,
    login: vi.fn(),
    logout: vi.fn(),
    refresh: vi.fn(),
    switchTenant: vi.fn(),
    hasPermission: (perm: string) => permissions.includes(perm),
    hasAnyPermission: (perms: string[]) => perms.some((p) => permissions.includes(p)),
    activeMembership: auth.memberships[0],
  };
}

function setupDefaultMocks() {
  mockListIncidents.mockResolvedValue({ ok: true, status: 200, data: [INCIDENT_OPEN] });
  mockListIncidentEvents.mockResolvedValue({ ok: true, status: 200, data: [INCIDENT_EVENT] });
  mockListAlertChannels.mockResolvedValue({ ok: true, status: 200, data: [WEBHOOK_CHANNEL] });
  mockListInAppInbox.mockResolvedValue({ ok: true, status: 200, data: [INBOX_NOTIF] });
  mockListIncidentNotifications.mockResolvedValue({ ok: true, status: 200, data: [INBOX_NOTIF] });
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("IncidentsPage (M12.8)", () => {
  it("independently enforces ops.read, ops.incidents.manage, and ops.alerts.manage, and explains missing ops.read", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();

    // 1. ops.read only: sees data, hides all mutating controls
    mockUseAuth.mockReturnValue(makeAuth(["ops.read"]));
    const { unmount } = render(<IncidentsPage />);

    expect(await screen.findByText("Core Router R1 unreachable")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Create Alert Channel/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Timeline & Actions/i }));
    expect(await screen.findByText("DETECTED")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Acknowledge" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Post Comment/i })).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("tab", { name: /Alert Channels/i }));
    expect(await screen.findByText("Primary Ops Webhook")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Edit \/ Rotate/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /NOC Inbox/i }));
    expect(await screen.findByText("UNREAD")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Mark Read/i })).not.toBeInTheDocument();

    unmount();

    // 2. Write-only ops.incidents.manage WITHOUT ops.read: fires zero read calls and shows L1 explanation
    vi.clearAllMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.incidents.manage"]));
    render(<IncidentsPage />);

    expect(
      await screen.findByText(/Your account does not hold the/i)
    ).toBeInTheDocument();
    expect(mockListIncidents).not.toHaveBeenCalled();
    expect(mockListAlertChannels).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /Create Alert Channel/i })).not.toBeInTheDocument();
  });

  it("executes incident lifecycle transitions, comments, and handles 409 transition conflicts", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.incidents.manage"]));
    mockAcknowledgeIncident.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...INCIDENT_OPEN, status: "ACKNOWLEDGED" },
    });
    mockAddIncidentComment.mockResolvedValue({
      ok: true,
      status: 201,
      data: {
        ...INCIDENT_EVENT,
        id: "ev-comment-1",
        event_type: "COMMENTED",
        reason: "Checking upstream BGP peer",
      },
    });
    mockResolveIncident.mockResolvedValue({
      ok: false,
      status: 409,
      errorCode: "incident_transition_error",
      error: "Incident was already closed by another operator.",
    });

    render(<IncidentsPage />);

    await user.click(await screen.findByRole("button", { name: /Timeline & Actions/i }));
    await user.click(await screen.findByRole("button", { name: "Acknowledge" }));

    await waitFor(() => {
      expect(mockAcknowledgeIncident).toHaveBeenCalledWith(INCIDENT_OPEN.id, undefined);
    });

    await user.type(screen.getByLabelText(/Add operator comment/i), "Checking upstream BGP peer");
    await user.click(screen.getByRole("button", { name: /Post Comment/i }));
    expect(await screen.findByText("Checking upstream BGP peer")).toBeInTheDocument();

    // Guarded Resolve -> ConfirmDialog -> 409 conflict alert
    await user.click(screen.getByRole("button", { name: "Resolve" }));
    await user.type(screen.getByLabelText(/Reason \/ notes/i), "Fiber link restored");
    await user.click(screen.getByRole("button", { name: /Continue to confirmation/i }));
    await user.click(screen.getByRole("button", { name: /Confirm resolve/i }));

    expect(await screen.findByText(/incident_transition_error/i)).toBeInTheDocument();
  });

  it("confirms scoped maintenance suppression and displays the truncated batch warning", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.incidents.manage"]));
    mockSuppressScopedIncidents.mockResolvedValue({
      ok: true,
      status: 200,
      data: {
        tenant_id: "t-1",
        source_subsystem: "NETWORK",
        resource_type: null,
        resource_id: null,
        suppressed_count: 100,
        incident_ids: ["inc-1"],
        truncated: true,
      },
    });

    render(<IncidentsPage />);

    await user.click(screen.getByRole("tab", { name: /Maintenance Suppression/i }));
    await user.type(
      screen.getByLabelText(/Maintenance reason/i),
      "Core router firmware upgrade window"
    );
    await user.click(screen.getByRole("button", { name: /Suppress matching incidents/i }));
    await user.click(screen.getByRole("button", { name: /Confirm scoped suppression/i }));

    await waitFor(() => {
      expect(mockSuppressScopedIncidents).toHaveBeenCalledTimes(1);
    });
    expect(await screen.findByText(/Truncated at batch limit/i)).toBeInTheDocument();
  });

  it("wipes write-only webhook secrets on failed creation and requires confirmation for secret rotation", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.alerts.manage"]));
    mockCreateAlertChannel.mockResolvedValue({
      ok: false,
      status: 422,
      errorCode: "alert_configuration_error",
      error: "Webhook URL host is not allowed.",
    });
    mockUpdateAlertChannel.mockResolvedValue({
      ok: true,
      status: 200,
      data: { ...WEBHOOK_CHANNEL, secret_key_version: 2 },
    });

    render(<IncidentsPage />);

    // Failed webhook creation must still clear the secret input immediately
    await user.click(await screen.findByRole("button", { name: /Create Alert Channel/i }));
    await user.type(screen.getByLabelText(/Channel name/i), "Bad Webhook");
    await user.selectOptions(screen.getByLabelText(/Channel type/i), "WEBHOOK");
    await user.type(screen.getByLabelText(/Webhook URL/i), "https://127.0.0.1/hook");
    const secretInput = screen.getByLabelText(/Write-only HMAC/i) as HTMLInputElement;
    await user.type(secretInput, "super-secret-value");
    await user.click(screen.getByRole("button", { name: "Create channel" }));

    expect(await screen.findByText(/alert_configuration_error/i)).toBeInTheDocument();
    expect(secretInput.value).toBe("");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    // Edit & rotate secret -> requires ConfirmDialog
    await user.click(screen.getByRole("tab", { name: /Alert Channels/i }));
    await user.click(await screen.findByRole("button", { name: /Edit \/ Rotate/i }));
    await user.type(screen.getByLabelText(/Rotate write-only secret/i), "rotated-secret-v2");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText(/Confirm alert channel update\?/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save channel changes" }));

    await waitFor(() => {
      expect(mockUpdateAlertChannel).toHaveBeenCalledWith(
        WEBHOOK_CHANNEL.id,
        expect.objectContaining({ secret: "rotated-secret-v2" })
      );
    });
  });

  it("marks shared NOC inbox notifications read and surfaces safe timeout guidance on status 0", async () => {
    const user = userEvent.setup();
    setupDefaultMocks();
    mockUseAuth.mockReturnValue(makeAuth(["ops.read", "ops.incidents.manage"]));
    mockMarkInAppNotificationRead.mockResolvedValue({
      ok: false,
      status: 0,
      error: "Network error",
    });

    render(<IncidentsPage />);

    await user.click(screen.getByRole("tab", { name: /NOC Inbox/i }));
    await user.click(await screen.findByRole("button", { name: "Mark Read" }));

    expect(
      await screen.findByText(/Refresh and verify current state before retrying/i)
    ).toBeInTheDocument();
  });
});
