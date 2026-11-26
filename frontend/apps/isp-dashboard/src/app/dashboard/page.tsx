"use client";

import type {
  AuthState,
  SessionSummary,
  TenantSettings,
  TenantSummary,
  TenantWorkspace,
} from "@wiflow/types";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { apiRequest } from "@/lib/auth-api";

type ActiveTab = "overview" | "settings" | "sessions" | "platform";

export default function DashboardPage() {
  const router = useRouter();
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [workspace, setWorkspace] = useState<TenantWorkspace | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [platformTenants, setPlatformTenants] = useState<TenantSummary[]>([]);
  const [activeTab, setActiveTab] = useState<ActiveTab>("overview");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Settings form state
  const [brandName, setBrandName] = useState("");
  const [supportEmail, setSupportEmail] = useState("");
  const [supportPhone, setSupportPhone] = useState("");
  const [primaryColor, setPrimaryColor] = useState("#0284C7");

  const hydrateTenantAndPlatform = useCallback(async (authData: AuthState) => {
    const [sessionsRes, tenantRes, platformRes] = await Promise.all([
      apiRequest<SessionSummary[]>("/api/v1/auth/sessions"),
      authData.active_tenant_id && authData.permissions.includes("tenants.read")
        ? apiRequest<TenantWorkspace>("/api/v1/tenants/me")
        : Promise.resolve({ ok: false, status: 0, data: null, error: null }),
      authData.user.is_platform_admin
        ? apiRequest<TenantSummary[]>("/api/v1/platform/tenants")
        : Promise.resolve({ ok: false, status: 0, data: null, error: null }),
    ]);

    if (sessionsRes.ok && sessionsRes.data) {
      setSessions(sessionsRes.data);
    }
    if (tenantRes.ok && tenantRes.data) {
      setWorkspace(tenantRes.data);
      setBrandName(tenantRes.data.settings.brand_name || "");
      setSupportEmail(tenantRes.data.settings.support_email || "");
      setSupportPhone(tenantRes.data.settings.support_phone_e164 || "");
      setPrimaryColor(tenantRes.data.settings.primary_color || "#0284C7");
    } else {
      setWorkspace(null);
    }
    if (platformRes.ok && platformRes.data) {
      setPlatformTenants(platformRes.data);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function init() {
      const meRes = await apiRequest<AuthState>("/api/v1/auth/me");
      if (cancelled) return;
      if (!meRes.ok || !meRes.data) {
        if (meRes.status === 401) {
          router.replace("/login");
          return;
        }
        setError(meRes.error || "Unable to load session.");
        setLoading(false);
        return;
      }
      setAuth(meRes.data);
      await hydrateTenantAndPlatform(meRes.data);
      if (!cancelled) {
        setLoading(false);
      }
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [router, hydrateTenantAndPlatform]);

  async function handleSwitchTenant(tenantId: string) {
    setError(null);
    setNotice(null);
    const res = await apiRequest<AuthState>("/api/v1/auth/switch-tenant", {
      method: "POST",
      body: JSON.stringify({ tenant_id: tenantId }),
    });
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to switch tenant.");
      return;
    }
    setAuth(res.data);
    await hydrateTenantAndPlatform(res.data);
  }

  async function handleSaveSettings(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    const res = await apiRequest<TenantSettings>("/api/v1/tenants/me/settings", {
      method: "PATCH",
      body: JSON.stringify({
        brand_name: brandName || null,
        support_email: supportEmail || null,
        support_phone_e164: supportPhone || null,
        primary_color: primaryColor || null,
      }),
    });
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to save settings.");
      return;
    }
    setNotice("Business settings updated.");
    if (auth) await hydrateTenantAndPlatform(auth);
  }

  async function handleRevokeSession(sessionId: string) {
    setError(null);
    const res = await apiRequest<{ message: string }>(`/api/v1/auth/sessions/${sessionId}`, {
      method: "DELETE",
    });
    if (!res.ok) {
      setError(res.error || "Unable to revoke session.");
      return;
    }
    if (auth && sessionId === auth.session_id) {
      router.replace("/login");
      return;
    }
    if (auth) await hydrateTenantAndPlatform(auth);
  }

  async function handleLogout() {
    await apiRequest<{ message: string }>("/api/v1/auth/logout", { method: "POST" });
    router.replace("/login");
  }

  if (loading) {
    return (
      <main className="flex min-h-screen items-center justify-center p-6">
        <p className="text-sm text-slate-600">Loading workspace...</p>
      </main>
    );
  }

  if (!auth) return null;

  const canManageSettings = auth.permissions.includes("tenants.manage");

  return (
    <div className="flex min-h-screen bg-slate-50">
      <aside className="w-64 border-r border-slate-200 bg-white px-4 py-6">
        <div className="px-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-sky-600">WiFiFlow</p>
          <p className="mt-0.5 text-sm font-semibold text-slate-900">
            {workspace?.settings.brand_name || workspace?.tenant.name || "ISP Operations"}
          </p>
        </div>

        <nav className="mt-6 space-y-1 text-sm">
          <button
            onClick={() => setActiveTab("overview")}
            className={`w-full rounded-lg px-3 py-2 text-left font-medium ${
              activeTab === "overview"
                ? "bg-sky-50 text-sky-700"
                : "text-slate-700 hover:bg-slate-50"
            }`}
          >
            Overview
          </button>
          <button
            onClick={() => setActiveTab("settings")}
            className={`w-full rounded-lg px-3 py-2 text-left font-medium ${
              activeTab === "settings"
                ? "bg-sky-50 text-sky-700"
                : "text-slate-700 hover:bg-slate-50"
            }`}
          >
            Business Settings
          </button>
          <button
            onClick={() => setActiveTab("sessions")}
            className={`w-full rounded-lg px-3 py-2 text-left font-medium ${
              activeTab === "sessions"
                ? "bg-sky-50 text-sky-700"
                : "text-slate-700 hover:bg-slate-50"
            }`}
          >
            Active Sessions
          </button>
          {auth.user.is_platform_admin && (
            <button
              onClick={() => setActiveTab("platform")}
              className={`w-full rounded-lg px-3 py-2 text-left font-medium ${
                activeTab === "platform"
                  ? "bg-sky-50 text-sky-700"
                  : "text-slate-700 hover:bg-slate-50"
              }`}
            >
              Platform Tenants
            </button>
          )}
        </nav>

        <div className="mt-8 border-t border-slate-100 px-2 pt-4 text-xs text-slate-400">
          Upcoming milestones: Customers, Packages, Routers, FreeRADIUS, M-Pesa
        </div>
      </aside>

      <main className="flex-1 p-8">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 pb-4">
          <div>
            <h1 className="text-xl font-semibold text-slate-900">
              {workspace?.tenant.name || "Select a Tenant"}
            </h1>
            <p className="text-xs text-slate-500">
              Signed in as {auth.user.full_name} ({auth.user.email})
            </p>
          </div>
          <button
            onClick={handleLogout}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Sign out
          </button>
        </header>

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
          >
            {error}
          </div>
        )}
        {notice && (
          <div className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800">
            {notice}
          </div>
        )}

        {activeTab === "overview" && (
          <div className="mt-6 space-y-6">
            <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <h2 className="text-base font-semibold text-slate-900">Tenant Switcher</h2>
              {auth.memberships.length === 0 ? (
                <p className="mt-2 text-sm text-slate-600">
                  No active tenant memberships assigned yet.
                </p>
              ) : (
                <div className="mt-4 flex flex-wrap gap-3">
                  {auth.memberships.map((m) => (
                    <button
                      key={m.membership_id}
                      onClick={() => handleSwitchTenant(m.tenant_id)}
                      className={`rounded-lg border px-3 py-2 text-left text-sm ${
                        m.tenant_id === auth.active_tenant_id
                          ? "border-sky-600 bg-sky-50 text-sky-900"
                          : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                      }`}
                    >
                      <div className="font-medium">{m.tenant_name}</div>
                      <div className="text-xs text-slate-500">
                        {m.roles.join(", ") || "No roles"}
                      </div>
                    </button>
                  ))}
                </div>
              )}
            </section>

            {workspace && (
              <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
                <h2 className="text-base font-semibold text-slate-900">
                  Tenant Profile & SaaS Plan
                </h2>
                <dl className="mt-4 grid grid-cols-2 gap-4 text-sm md:grid-cols-4">
                  <div>
                    <dt className="text-xs text-slate-500">Slug</dt>
                    <dd className="font-medium text-slate-900">{workspace.tenant.slug}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Status</dt>
                    <dd className="font-medium text-slate-900">{workspace.tenant.status}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">Currency / Timezone</dt>
                    <dd className="font-medium text-slate-900">
                      {workspace.tenant.currency_code} · {workspace.tenant.timezone}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500">SaaS Plan</dt>
                    <dd className="font-medium text-slate-900">
                      {workspace.subscription
                        ? `${workspace.subscription.plan_name} (${workspace.subscription.status})`
                        : "Unassigned"}
                    </dd>
                  </div>
                </dl>
              </section>
            )}
          </div>
        )}

        {activeTab === "settings" && (
          <section className="mt-6 max-w-xl rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-base font-semibold text-slate-900">Business Settings</h2>
            {!workspace ? (
              <p className="mt-2 text-sm text-slate-600">Select an active tenant to view settings.</p>
            ) : (
              <form onSubmit={handleSaveSettings} className="mt-4 space-y-4">
                <div>
                  <label className="block text-sm font-medium text-slate-700">Brand name</label>
                  <input
                    type="text"
                    disabled={!canManageSettings}
                    value={brandName}
                    onChange={(e) => setBrandName(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700">Support email</label>
                  <input
                    type="email"
                    disabled={!canManageSettings}
                    value={supportEmail}
                    onChange={(e) => setSupportEmail(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700">
                    Support phone (E.164)
                  </label>
                  <input
                    type="text"
                    disabled={!canManageSettings}
                    value={supportPhone}
                    onChange={(e) => setSupportPhone(e.target.value)}
                    placeholder="+254700000000"
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700">Primary color</label>
                  <input
                    type="text"
                    disabled={!canManageSettings}
                    value={primaryColor}
                    onChange={(e) => setPrimaryColor(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-50"
                  />
                </div>
                {canManageSettings && (
                  <button
                    type="submit"
                    className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700"
                  >
                    Save settings
                  </button>
                )}
              </form>
            )}
          </section>
        )}

        {activeTab === "sessions" && (
          <section className="mt-6 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-base font-semibold text-slate-900">Active Sessions</h2>
            <div className="mt-4 divide-y divide-slate-100">
              {sessions.map((s) => (
                <div key={s.id} className="flex items-center justify-between py-3 text-sm">
                  <div>
                    <p className="font-medium text-slate-800">
                      {s.is_current ? "Current session" : "Active session"} ·{" "}
                      {s.ip_address || "unknown IP"}
                    </p>
                    <p className="text-xs text-slate-500">
                      Last seen: {new Date(s.last_seen_at).toLocaleString()}
                    </p>
                  </div>
                  <button
                    onClick={() => handleRevokeSession(s.id)}
                    className="rounded border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
                  >
                    Revoke
                  </button>
                </div>
              ))}
            </div>
          </section>
        )}

        {activeTab === "platform" && auth.user.is_platform_admin && (
          <section className="mt-6 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <h2 className="text-base font-semibold text-slate-900">Platform Tenants</h2>
            <div className="mt-4 divide-y divide-slate-100 text-sm">
              {platformTenants.length === 0 ? (
                <p className="text-slate-600">No tenants onboarded yet.</p>
              ) : (
                platformTenants.map((t) => (
                  <div key={t.id} className="flex items-center justify-between py-3">
                    <div>
                      <p className="font-medium text-slate-900">
                        {t.name} <span className="text-xs text-slate-500">({t.slug})</span>
                      </p>
                      <p className="text-xs text-slate-500">
                        {t.status} · Plan: {t.subscription?.plan_name || "None"} (
                        {t.subscription?.status || "N/A"})
                      </p>
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
