"use client";

import type { SessionSummary, TenantSettings, TenantWorkspace } from "@wiflow/types";
import { useCallback, useEffect, useState } from "react";

import {
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  PageHeader,
  StatusBadge,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { apiRequest } from "@/lib/api-client";
import { sanitizeHexColor } from "@/lib/navigation";

function BusinessSettingsForm({
  workspace,
  canManageSettings,
  onSaved,
}: {
  workspace: TenantWorkspace;
  canManageSettings: boolean;
  onSaved: () => Promise<void>;
}) {
  const [brandName, setBrandName] = useState(workspace.settings.brand_name || "");
  const [supportEmail, setSupportEmail] = useState(workspace.settings.support_email || "");
  const [supportPhone, setSupportPhone] = useState(workspace.settings.support_phone_e164 || "");
  const [primaryColor, setPrimaryColor] = useState(
    sanitizeHexColor(workspace.settings.primary_color)
  );
  const [savingSettings, setSavingSettings] = useState(false);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [settingsNotice, setSettingsNotice] = useState<string | null>(null);

  async function handleSaveSettings(event: React.FormEvent) {
    event.preventDefault();
    setSettingsError(null);
    setSettingsNotice(null);

    if (primaryColor && !/^#[0-9a-fA-F]{6}$/.test(primaryColor.trim())) {
      setSettingsError("Primary color must be a valid 6-digit hex code (e.g. #0284C7).");
      return;
    }

    setSavingSettings(true);
    const res = await apiRequest<TenantSettings>("/api/v1/tenants/me/settings", {
      method: "PATCH",
      body: JSON.stringify({
        brand_name: brandName.trim() || null,
        support_email: supportEmail.trim() || null,
        support_phone_e164: supportPhone.trim() || null,
        primary_color: primaryColor.trim() || null,
      }),
    });
    setSavingSettings(false);

    if (!res.ok) {
      setSettingsError(res.error || "Unable to save workspace settings.");
      return;
    }
    setSettingsNotice("Business settings updated.");
    await onSaved();
  }

  return (
    <>
      {settingsError && <ErrorBanner message={settingsError} className="mt-4" />}
      {settingsNotice && (
        <div
          role="status"
          className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
        >
          {settingsNotice}
        </div>
      )}

      <form onSubmit={handleSaveSettings} className="mt-5 space-y-4">
        <div>
          <label htmlFor="brand-name" className="block text-sm font-medium text-slate-700">
            Brand name
          </label>
          <input
            id="brand-name"
            type="text"
            disabled={!canManageSettings || savingSettings}
            value={brandName}
            onChange={(e) => setBrandName(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
          />
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="support-email" className="block text-sm font-medium text-slate-700">
              Support email
            </label>
            <input
              id="support-email"
              type="email"
              disabled={!canManageSettings || savingSettings}
              value={supportEmail}
              onChange={(e) => setSupportEmail(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
            />
          </div>

          <div>
            <label htmlFor="support-phone" className="block text-sm font-medium text-slate-700">
              Support phone (E.164)
            </label>
            <input
              id="support-phone"
              type="text"
              disabled={!canManageSettings || savingSettings}
              value={supportPhone}
              onChange={(e) => setSupportPhone(e.target.value)}
              placeholder="+254700000000"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
            />
          </div>
        </div>

        <div>
          <label htmlFor="primary-color" className="block text-sm font-medium text-slate-700">
            Primary accent color (Hex)
          </label>
          <div className="mt-1 flex items-center gap-3">
            <span
              aria-hidden="true"
              className="h-9 w-9 shrink-0 rounded-lg border border-slate-300"
              style={{ backgroundColor: sanitizeHexColor(primaryColor) }}
            />
            <input
              id="primary-color"
              type="text"
              disabled={!canManageSettings || savingSettings}
              value={primaryColor}
              onChange={(e) => setPrimaryColor(e.target.value)}
              placeholder="#0284C7"
              className="block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm disabled:bg-slate-50"
            />
          </div>
        </div>

        {canManageSettings && (
          <div className="pt-2">
            <button
              type="submit"
              disabled={savingSettings}
              className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
            >
              {savingSettings ? "Saving..." : "Save settings"}
            </button>
          </div>
        )}
      </form>
    </>
  );
}

export default function SettingsPage() {
  const { auth, workspace, hasPermission, refreshWorkspace, logout } = useAuth();

  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionsError, setSessionsError] = useState<string | null>(null);
  const [sessionToRevoke, setSessionToRevoke] = useState<SessionSummary | null>(null);
  const [revoking, setRevoking] = useState(false);

  const loadSessions = useCallback(async () => {
    setSessionsLoading(true);
    setSessionsError(null);
    const res = await apiRequest<SessionSummary[]>("/api/v1/auth/sessions");
    setSessionsLoading(false);
    if (!res.ok || !res.data) {
      setSessionsError(res.error || "Unable to load active sessions.");
      return;
    }
    setSessions(res.data);
  }, []);

  useEffect(() => {
    let active = true;
    async function fetchInitial() {
      const res = await apiRequest<SessionSummary[]>("/api/v1/auth/sessions");
      if (!active) return;
      setSessionsLoading(false);
      if (!res.ok || !res.data) {
        setSessionsError(res.error || "Unable to load active sessions.");
        return;
      }
      setSessions(res.data);
    }
    void fetchInitial();
    return () => {
      active = false;
    };
  }, []);

  const canManageSettings = hasPermission("tenants.manage");

  async function confirmRevokeSession() {
    if (!sessionToRevoke) return;
    setRevoking(true);
    const targetId = sessionToRevoke.id;
    const isCurrent = auth?.session_id === targetId;
    const res = await apiRequest<{ message: string }>(`/api/v1/auth/sessions/${targetId}`, {
      method: "DELETE",
    });
    setRevoking(false);
    setSessionToRevoke(null);

    if (!res.ok) {
      setSessionsError(res.error || "Unable to revoke session.");
      return;
    }
    if (isCurrent) {
      await logout();
      return;
    }
    await loadSessions();
  }

  const sessionColumns: DataTableColumn<SessionSummary>[] = [
    {
      key: "status",
      header: "Session",
      render: (s) => (
        <div className="flex items-center gap-2">
          <StatusBadge
            label={s.is_current ? "Current" : "Active"}
            tone={s.is_current ? "info" : "success"}
            dot
          />
          <span className="font-mono text-xs text-slate-600">{s.ip_address || "unknown IP"}</span>
        </div>
      ),
    },
    {
      key: "agent",
      header: "Client",
      render: (s) => (
        <span className="block max-w-xs truncate text-xs text-slate-600">
          {s.user_agent || "Unknown client"}
        </span>
      ),
    },
    {
      key: "lastSeen",
      header: "Last Seen",
      render: (s) => (
        <span className="text-xs text-slate-600">
          {new Date(s.last_seen_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (s) => (
        <button
          type="button"
          onClick={() => setSessionToRevoke(s)}
          className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
        >
          Revoke
        </button>
      ),
    },
  ];

  return (
    <div className="space-y-8">
      <PageHeader
        eyebrow="Administration"
        title="Workspace Settings & Sessions"
        description="Configure your ISP brand profile and manage active authenticated sessions."
      />

      {/* Business Settings */}
      <section className="max-w-2xl rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">Business Branding</h2>
          {!canManageSettings && <StatusBadge label="Read-only" tone="neutral" />}
        </div>

        {!workspace ? (
          <p className="mt-4 text-sm text-slate-600">
            Select an active tenant with <code className="text-xs">tenants.read</code> access to
            view workspace settings.
          </p>
        ) : (
          <BusinessSettingsForm
            key={workspace.tenant.id}
            workspace={workspace}
            canManageSettings={canManageSettings}
            onSaved={refreshWorkspace}
          />
        )}
      </section>

      {/* Active Sessions */}
      <section className="space-y-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Active Sessions</h2>
          <p className="text-xs text-slate-500">
            Revoking a session immediately invalidates its HttpOnly cookies and refresh token family.
          </p>
        </div>

        <DataTable
          columns={sessionColumns}
          rows={sessions}
          rowKey={(s) => s.id}
          loading={sessionsLoading}
          error={sessionsError}
          onRetry={() => void loadSessions()}
          emptyTitle="No active sessions"
          emptyDescription="No active authentication sessions were returned for your account."
          caption="Active authentication sessions"
        />
      </section>

      <ConfirmDialog
        open={sessionToRevoke !== null}
        title="Revoke authentication session?"
        description={
          sessionToRevoke?.is_current
            ? "You are revoking your current session and will be signed out immediately."
            : "The selected device will be signed out immediately and must re-authenticate."
        }
        confirmLabel="Revoke session"
        variant="danger"
        loading={revoking}
        onConfirm={() => void confirmRevokeSession()}
        onCancel={() => setSessionToRevoke(null)}
      />
    </div>
  );
}
