import type {
  AlertChannel,
  AlertChannelCreatePayload,
  AlertChannelUpdatePayload,
  IncidentEvent,
  IncidentNotification,
  OperationalIncident,
  ScopedIncidentSuppressPayload,
  ScopedIncidentSuppressResult,
} from "@wiflow/types";

import { apiRequest, buildQueryString, type ApiResult } from "@/lib/api-client";

// ---------------------------------------------------------------------------
// Tenant Incident Listing, Detail, Timeline & Lifecycle (M11.7.6)
// Strictly tenant-scoped — NEVER calls /api/v1/ops/platform/* endpoints.
// ---------------------------------------------------------------------------

export function listIncidents(params?: {
  status?: string;
  severity?: string;
  source_subsystem?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<OperationalIncident[]>> {
  const qs = buildQueryString({
    status: params?.status,
    severity: params?.severity,
    source_subsystem: params?.source_subsystem,
    limit: params?.limit ?? 25,
    offset: params?.offset ?? 0,
  });
  return apiRequest<OperationalIncident[]>(`/api/v1/ops/incidents${qs}`);
}

export function getIncident(incidentId: string): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}`);
}

export function listIncidentEvents(
  incidentId: string,
  params?: { limit?: number; offset?: number }
): Promise<ApiResult<IncidentEvent[]>> {
  const qs = buildQueryString({
    limit: params?.limit ?? 100,
    offset: params?.offset ?? 0,
  });
  return apiRequest<IncidentEvent[]>(`/api/v1/ops/incidents/${incidentId}/events${qs}`);
}

export function acknowledgeIncident(
  incidentId: string,
  reason?: string | null
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/acknowledge`, {
    method: "POST",
    body: JSON.stringify({ reason: reason?.trim() || null }),
  });
}

export function investigateIncident(
  incidentId: string,
  payload: { assigned_to_user_id?: string | null; reason?: string | null } = {}
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/investigate`, {
    method: "POST",
    body: JSON.stringify({
      assigned_to_user_id: payload.assigned_to_user_id ?? null,
      reason: payload.reason?.trim() || null,
    }),
  });
}

export function suppressIncident(
  incidentId: string,
  payload: { suppressed_until: string; reason: string }
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/suppress`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function unsuppressIncident(
  incidentId: string,
  reason: string
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/unsuppress`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function resolveIncident(
  incidentId: string,
  reason: string
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/resolve`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function reopenIncident(
  incidentId: string,
  reason: string
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/reopen`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function closeIncident(
  incidentId: string,
  reason: string
): Promise<ApiResult<OperationalIncident>> {
  return apiRequest<OperationalIncident>(`/api/v1/ops/incidents/${incidentId}/close`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function addIncidentComment(
  incidentId: string,
  comment: string
): Promise<ApiResult<IncidentEvent>> {
  return apiRequest<IncidentEvent>(`/api/v1/ops/incidents/${incidentId}/comments`, {
    method: "POST",
    body: JSON.stringify({ comment }),
  });
}

export function suppressScopedIncidents(
  payload: ScopedIncidentSuppressPayload
): Promise<ApiResult<ScopedIncidentSuppressResult>> {
  const maxItems = Math.max(1, Math.min(payload.max_items ?? 100, 200));
  return apiRequest<ScopedIncidentSuppressResult>("/api/v1/ops/incidents/suppress-scoped", {
    method: "POST",
    body: JSON.stringify({
      source_subsystem: payload.source_subsystem,
      suppressed_until: payload.suppressed_until,
      reason: payload.reason,
      resource_type: payload.resource_type?.trim() || null,
      resource_id: payload.resource_id?.trim() || null,
      max_items: maxItems,
    }),
  });
}

// ---------------------------------------------------------------------------
// Tenant Alert Channels, Shared NOC Inbox & Delivery Audit
// ---------------------------------------------------------------------------

export function listAlertChannels(params?: {
  enabled_only?: boolean;
}): Promise<ApiResult<AlertChannel[]>> {
  const qs = buildQueryString({
    enabled_only: params?.enabled_only ? "true" : undefined,
  });
  return apiRequest<AlertChannel[]>(`/api/v1/ops/alerts/channels${qs}`);
}

export function getAlertChannel(channelId: string): Promise<ApiResult<AlertChannel>> {
  return apiRequest<AlertChannel>(`/api/v1/ops/alerts/channels/${channelId}`);
}

export function createAlertChannel(
  payload: AlertChannelCreatePayload
): Promise<ApiResult<AlertChannel>> {
  return apiRequest<AlertChannel>("/api/v1/ops/alerts/channels", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateAlertChannel(
  channelId: string,
  payload: AlertChannelUpdatePayload
): Promise<ApiResult<AlertChannel>> {
  return apiRequest<AlertChannel>(`/api/v1/ops/alerts/channels/${channelId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function listInAppInbox(params?: {
  unread_only?: boolean;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<IncidentNotification[]>> {
  const qs = buildQueryString({
    unread_only: params?.unread_only ? "true" : undefined,
    limit: params?.limit ?? 25,
    offset: params?.offset ?? 0,
  });
  return apiRequest<IncidentNotification[]>(`/api/v1/ops/alerts/inbox${qs}`);
}

export function markInAppNotificationRead(
  notificationId: string
): Promise<ApiResult<IncidentNotification>> {
  return apiRequest<IncidentNotification>(`/api/v1/ops/alerts/inbox/${notificationId}/read`, {
    method: "POST",
  });
}

export function listIncidentNotifications(params?: {
  incident_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<ApiResult<IncidentNotification[]>> {
  const qs = buildQueryString({
    incident_id: params?.incident_id,
    status: params?.status,
    limit: params?.limit ?? 50,
    offset: params?.offset ?? 0,
  });
  return apiRequest<IncidentNotification[]>(`/api/v1/ops/alerts/notifications${qs}`);
}
