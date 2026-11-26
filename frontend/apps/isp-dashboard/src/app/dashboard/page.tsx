"use client";

import type { AuthState, SessionSummary } from "@wiflow/types";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { apiRequest } from "@/lib/auth-api";

export default function DashboardPage() {
  const router = useRouter();
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchWorkspaceData = useCallback(async () => {
    const meRes = await apiRequest<AuthState>("/api/v1/auth/me");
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
    const sessionsRes = await apiRequest<SessionSummary[]>("/api/v1/auth/sessions");
    if (sessionsRes.ok && sessionsRes.data) {
      setSessions(sessionsRes.data);
    }
    setLoading(false);
  }, [router]);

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
      const sessionsRes = await apiRequest<SessionSummary[]>("/api/v1/auth/sessions");
      if (cancelled) return;
      if (sessionsRes.ok && sessionsRes.data) {
        setSessions(sessionsRes.data);
      }
      setLoading(false);
    }
    void init();
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function handleSwitchTenant(tenantId: string) {
    setError(null);
    const res = await apiRequest<AuthState>("/api/v1/auth/switch-tenant", {
      method: "POST",
      body: JSON.stringify({ tenant_id: tenantId }),
    });
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to switch tenant.");
      return;
    }
    setAuth(res.data);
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
    await fetchWorkspaceData();
  }

  async function handleLogout() {
    await apiRequest<{ message: string }>("/api/v1/auth/logout", {
      method: "POST",
    });
    router.replace("/login");
  }

  if (loading) {
    return (
      <main className="mx-auto flex min-h-screen max-w-4xl items-center justify-center p-6">
        <p className="text-sm text-slate-600">Loading workspace...</p>
      </main>
    );
  }

  if (!auth) {
    return null;
  }

  return (
    <main className="mx-auto max-w-4xl space-y-6 px-6 py-10">
      <header className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div>
          <p className="text-xs font-semibold uppercase tracking-wider text-sky-600">
            WiFiFlow ISP Dashboard
          </p>
          <h1 className="mt-1 text-xl font-semibold text-slate-900">
            Welcome, {auth.user.full_name}
          </h1>
          <p className="text-xs text-slate-500">
            {auth.user.email}
            {auth.user.is_platform_admin ? " · Platform Admin" : ""}
          </p>
        </div>

        <button
          onClick={handleLogout}
          className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Sign out
        </button>
      </header>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700"
        >
          {error}
        </div>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">Tenant Workspace</h2>
        {auth.memberships.length === 0 ? (
          <p className="mt-2 text-sm text-slate-600">
            You do not have any active tenant memberships yet.
          </p>
        ) : (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            {auth.memberships.map((m) => {
              const isActive = m.tenant_id === auth.active_tenant_id;
              return (
                <button
                  key={m.membership_id}
                  onClick={() => handleSwitchTenant(m.tenant_id)}
                  className={`rounded-lg border px-3 py-2 text-left text-sm ${
                    isActive
                      ? "border-sky-600 bg-sky-50 text-sky-900"
                      : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  <div className="font-medium">{m.tenant_name}</div>
                  <div className="text-xs text-slate-500">
                    {m.roles.join(", ") || "No roles assigned"}
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {auth.permissions.length > 0 && (
          <div className="mt-4 border-t border-slate-100 pt-4">
            <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
              Active Permissions
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {auth.permissions.map((perm) => (
                <span
                  key={perm}
                  className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700"
                >
                  {perm}
                </span>
              ))}
            </div>
          </div>
        )}
      </section>

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-base font-semibold text-slate-900">Active Sessions</h2>
        <div className="mt-4 divide-y divide-slate-100">
          {sessions.map((s) => (
            <div key={s.id} className="flex items-center justify-between py-3 text-sm">
              <div>
                <p className="font-medium text-slate-800">
                  {s.is_current ? "Current session" : "Active session"} · {s.ip_address || "unknown IP"}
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
    </main>
  );
}
