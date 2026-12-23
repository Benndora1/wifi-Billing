"use client";

import type {
  InvitationResult,
  SessionSummary,
  TenantSettings,
  TenantWorkspace,
} from "@wiflow/types";
import { LogOut, Palette, UserPlus } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  PageHeader,
  StatusBadge,
  ThemeToggle,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import { apiRequest } from "@/lib/api-client";
import { sanitizeHexColor } from "@/lib/navigation";

const INVITABLE_ROLES = [
  { code: "isp_admin", label: "ISP Administrator (isp_admin)" },
  { code: "network_admin", label: "Network Administrator (network_admin)" },
  { code: "accountant", label: "Accountant (accountant)" },
  { code: "customer_support", label: "Customer Support (customer_support)" },
  { code: "agent", label: "Agent (agent)" },
  { code: "isp_owner", label: "ISP Owner (isp_owner)" },
] as const;

function isSafeHttpUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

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
  const [logoUrl, setLogoUrl] = useState(workspace.settings.logo_url || "");
  const [portalWelcome, setPortalWelcome] = useState(
    workspace.settings.portal_welcome_message || ""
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

    const trimmedLogo = logoUrl.trim();
    if (trimmedLogo && !isSafeHttpUrl(trimmedLogo)) {
      setSettingsError("Logo URL must be a valid http:// or https:// URL.");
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
        logo_url: trimmedLogo || null,
        portal_welcome_message: portalWelcome.trim() || null,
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
          className="mt-4 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-300"
        >
          {settingsNotice}
        </div>
      )}

      <form onSubmit={handleSaveSettings} className="mt-5 space-y-4">
        <div>
          <label htmlFor="brand-name" className="block text-sm font-medium text-foreground">
            Brand name
          </label>
          <input
            id="brand-name"
            type="text"
            disabled={!canManageSettings || savingSettings}
            value={brandName}
            onChange={(e) => setBrandName(e.target.value)}
            className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-60"
          />
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="support-email" className="block text-sm font-medium text-foreground">
              Support email
            </label>
            <input
              id="support-email"
              type="email"
              disabled={!canManageSettings || savingSettings}
              value={supportEmail}
              onChange={(e) => setSupportEmail(e.target.value)}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-60"
            />
          </div>

          <div>
            <label htmlFor="support-phone" className="block text-sm font-medium text-foreground">
              Support phone (E.164)
            </label>
            <input
              id="support-phone"
              type="text"
              disabled={!canManageSettings || savingSettings}
              value={supportPhone}
              onChange={(e) => setSupportPhone(e.target.value)}
              placeholder="+254700000000"
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-60"
            />
          </div>
        </div>

        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="primary-color" className="block text-sm font-medium text-foreground">
              Primary accent color (Hex)
            </label>
            <div className="mt-1 flex items-center gap-3">
              <span
                aria-hidden="true"
                className="h-9 w-9 shrink-0 rounded-lg border border-border"
                style={{ backgroundColor: sanitizeHexColor(primaryColor) }}
              />
              <input
                id="primary-color"
                type="text"
                disabled={!canManageSettings || savingSettings}
                value={primaryColor}
                onChange={(e) => setPrimaryColor(e.target.value)}
                placeholder="#0284C7"
                className="block w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-sm text-foreground disabled:opacity-60"
              />
            </div>
          </div>

          <div>
            <label htmlFor="logo-url" className="block text-sm font-medium text-foreground">
              Brand logo URL
            </label>
            <input
              id="logo-url"
              type="url"
              disabled={!canManageSettings || savingSettings}
              value={logoUrl}
              onChange={(e) => setLogoUrl(e.target.value)}
              placeholder="https://cdn.example.co.ke/logo.png"
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-60"
            />
          </div>
        </div>

        <div>
          <label
            htmlFor="portal-welcome-message"
            className="block text-sm font-medium text-foreground"
          >
            Captive portal welcome message
          </label>
          <textarea
            id="portal-welcome-message"
            rows={3}
            maxLength={500}
            disabled={!canManageSettings || savingSettings}
            value={portalWelcome}
            onChange={(e) => setPortalWelcome(e.target.value)}
            placeholder="Welcome to Savannah Fiber Wi-Fi. Select a package to get connected."
            className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground disabled:opacity-60"
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Displayed to hotspot subscribers on the captive portal login screen (up to 500 chars).
          </p>
        </div>

        {canManageSettings && (
          <div className="pt-2">
            <button
              type="submit"
              disabled={savingSettings}
              className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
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

  // Revoke all sessions confirmation
  const [revokeAllConfirmOpen, setRevokeAllConfirmOpen] = useState(false);
  const [revokingAll, setRevokingAll] = useState(false);

  // Staff invitations (strictly gated on members.invite)
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<string>("isp_admin");
  const [inviting, setInviting] = useState(false);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [inviteNotice, setInviteNotice] = useState<string | null>(null);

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
  const canInviteMembers = hasPermission("members.invite");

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

  async function confirmRevokeAllSessions() {
    if (revokingAll) return;
    setRevokingAll(true);
    setSessionsError(null);
    const res = await apiRequest<{ message: string }>("/api/v1/auth/sessions/revoke-all", {
      method: "POST",
    });
    setRevokingAll(false);
    setRevokeAllConfirmOpen(false);

    if (!res.ok) {
      setSessionsError(res.error || "Unable to revoke all sessions.");
      return;
    }
    await logout();
  }

  async function handleInviteMember(event: React.FormEvent) {
    event.preventDefault();
    if (!canInviteMembers || inviting) return;
    setInviteError(null);
    setInviteNotice(null);

    const trimmedEmail = inviteEmail.trim();
    if (!trimmedEmail) {
      setInviteError("Please enter a valid email address.");
      return;
    }

    setInviting(true);
    const res = await apiRequest<InvitationResult>("/api/v1/auth/invitations", {
      method: "POST",
      body: JSON.stringify({
        email: trimmedEmail,
        role_code: inviteRole,
      }),
    });
    setInviting(false);

    if (!res.ok || !res.data) {
      setInviteError(res.error || "Unable to send staff invitation.");
      return;
    }

    setInviteEmail("");
    setInviteNotice(
      `Invitation issued to ${res.data.email} with role ${inviteRole} (expires ${new Date(
        res.data.expires_at
      ).toLocaleString()}).`
    );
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
          <span className="font-mono text-xs text-muted-foreground">
            {s.ip_address || "unknown IP"}
          </span>
        </div>
      ),
    },
    {
      key: "agent",
      header: "Client",
      render: (s) => (
        <span className="block max-w-xs truncate text-xs text-muted-foreground">
          {s.user_agent || "Unknown client"}
        </span>
      ),
    },
    {
      key: "lastSeen",
      header: "Last Seen",
      render: (s) => (
        <span className="text-xs text-muted-foreground">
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
          className="rounded-lg border border-rose-500/30 px-2.5 py-1 text-xs font-medium text-rose-600 hover:bg-rose-500/10 dark:text-rose-400"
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
        description="Configure your ISP brand profile, theme preferences, staff invitations, and active authenticated sessions."
      />

      <div className="grid gap-6 lg:grid-cols-3">
        {/* Business Settings */}
        <section className="rounded-xl border border-border bg-card p-6 shadow-xs lg:col-span-2">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-foreground">Business Branding</h2>
            {!canManageSettings && <StatusBadge label="Read-only" tone="neutral" />}
          </div>

          {!workspace ? (
            <p className="mt-4 text-sm text-muted-foreground">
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

        {/* Appearance & Preferences */}
        <section className="space-y-4 rounded-xl border border-border bg-card p-6 shadow-xs">
          <div className="flex items-center gap-2">
            <Palette className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <h2 className="text-base font-semibold text-foreground">Appearance</h2>
          </div>
          <p className="text-xs text-muted-foreground">
            Choose how the WiFlow dashboard renders on this device. Your preference is saved locally
            and syncs immediately without reloading.
          </p>
          <div className="pt-1">
            <ThemeToggle />
          </div>
          <div className="rounded-lg border border-border bg-muted/40 p-3 text-xs text-muted-foreground">
            Multi-factor authentication (MFA) configuration is deferred until backend MFA support is
            introduced.
          </div>
        </section>
      </div>

      {/* Staff Invitations (strictly gated on members.invite) */}
      {canInviteMembers && workspace && (
        <section className="max-w-2xl rounded-xl border border-border bg-card p-6 shadow-xs">
          <div className="flex items-center gap-2">
            <UserPlus className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <h2 className="text-base font-semibold text-foreground">Invite Staff Member</h2>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Invite a team member to <strong>{workspace.tenant.name}</strong> with a tenant role.
            Staff directory listing and role editing are deferred until backend member-list
            endpoints are available.
          </p>

          {inviteError && <ErrorBanner message={inviteError} className="mt-4" />}
          {inviteNotice && (
            <div
              role="status"
              className="mt-4 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-700 dark:text-emerald-300"
            >
              {inviteNotice}
            </div>
          )}

          <form onSubmit={handleInviteMember} className="mt-4 grid gap-4 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label htmlFor="invite-email" className="block text-sm font-medium text-foreground">
                Staff email
              </label>
              <input
                id="invite-email"
                type="email"
                required
                disabled={inviting}
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="operator@savannah.co.ke"
                className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
              />
            </div>

            <div>
              <label htmlFor="invite-role" className="block text-sm font-medium text-foreground">
                Role
              </label>
              <select
                id="invite-role"
                disabled={inviting}
                value={inviteRole}
                onChange={(e) => setInviteRole(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground"
              >
                {INVITABLE_ROLES.map((r) => (
                  <option key={r.code} value={r.code}>
                    {r.label}
                  </option>
                ))}
              </select>
            </div>

            <div className="sm:col-span-3">
              <button
                type="submit"
                disabled={inviting}
                className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
              >
                {inviting ? "Sending invitation..." : "Send invitation"}
              </button>
            </div>
          </form>
        </section>
      )}

      {/* Active Sessions */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-foreground">Active Sessions</h2>
            <p className="text-xs text-muted-foreground">
              Revoking a session immediately invalidates its HttpOnly cookies and refresh token
              family.
            </p>
          </div>
          <button
            type="button"
            disabled={revokingAll}
            onClick={() => setRevokeAllConfirmOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-700 hover:bg-rose-500/20 disabled:opacity-50 dark:text-rose-300"
          >
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            Revoke All Sessions
          </button>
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

      <ConfirmDialog
        open={revokeAllConfirmOpen}
        title="Revoke all active sessions?"
        description="This immediately signs out every device and browser — including your current session — and invalidates all refresh tokens."
        confirmLabel="Revoke all sessions"
        variant="danger"
        loading={revokingAll}
        onConfirm={() => void confirmRevokeAllSessions()}
        onCancel={() => setRevokeAllConfirmOpen(false)}
      />
    </div>
  );
}
