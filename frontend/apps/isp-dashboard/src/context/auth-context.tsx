"use client";

import type { AuthState, TenantWorkspace } from "@wiflow/types";
import { useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { apiRequest, onUnauthenticated } from "@/lib/api-client";

export interface AuthContextValue {
  auth: AuthState | null;
  workspace: TenantWorkspace | null;
  loading: boolean;
  switchingTenant: boolean;
  error: string | null;
  hasPermission: (permission: string) => boolean;
  hasAnyPermission: (permissions: string[]) => boolean;
  switchTenant: (tenantId: string) => Promise<boolean>;
  refreshAuth: () => Promise<void>;
  refreshWorkspace: () => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [workspace, setWorkspace] = useState<TenantWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [switchingTenant, setSwitchingTenant] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadWorkspace = useCallback(async (authData: AuthState) => {
    if (!authData.active_tenant_id || !authData.permissions.includes("tenants.read")) {
      setWorkspace(null);
      return;
    }
    const tenantRes = await apiRequest<TenantWorkspace>("/api/v1/tenants/me");
    if (tenantRes.ok && tenantRes.data) {
      setWorkspace(tenantRes.data);
    } else {
      setWorkspace(null);
    }
  }, []);

  const refreshAuth = useCallback(async () => {
    setError(null);
    const meRes = await apiRequest<AuthState>("/api/v1/auth/me");
    if (!meRes.ok || !meRes.data) {
      if (meRes.status === 401) {
        setAuth(null);
        setWorkspace(null);
        router.replace("/login");
        return;
      }
      setError(meRes.error || "Unable to verify your session.");
      setLoading(false);
      return;
    }
    setAuth(meRes.data);
    await loadWorkspace(meRes.data);
    setLoading(false);
  }, [loadWorkspace, router]);

  useEffect(() => {
    let active = true;
    async function hydrate() {
      const meRes = await apiRequest<AuthState>("/api/v1/auth/me");
      if (!active) return;
      if (!meRes.ok || !meRes.data) {
        if (meRes.status === 401) {
          setAuth(null);
          setWorkspace(null);
          router.replace("/login");
          return;
        }
        setError(meRes.error || "Unable to load your workspace session.");
        setLoading(false);
        return;
      }
      setAuth(meRes.data);
      await loadWorkspace(meRes.data);
      if (active) {
        setLoading(false);
      }
    }
    void hydrate();

    const unsubscribe = onUnauthenticated(() => {
      if (!active) return;
      setAuth(null);
      setWorkspace(null);
      router.replace("/login");
    });

    return () => {
      active = false;
      unsubscribe();
    };
  }, [loadWorkspace, router]);

  const switchTenant = useCallback(
    async (tenantId: string): Promise<boolean> => {
      setError(null);
      setSwitchingTenant(true);
      const res = await apiRequest<AuthState>("/api/v1/auth/switch-tenant", {
        method: "POST",
        body: JSON.stringify({ tenant_id: tenantId }),
      });
      setSwitchingTenant(false);
      if (!res.ok || !res.data) {
        setError(res.error || "Unable to switch tenant workspace.");
        return false;
      }
      setAuth(res.data);
      await loadWorkspace(res.data);
      return true;
    },
    [loadWorkspace]
  );

  const refreshWorkspace = useCallback(async () => {
    if (auth) {
      await loadWorkspace(auth);
    }
  }, [auth, loadWorkspace]);

  const logout = useCallback(async () => {
    await apiRequest<{ message: string }>("/api/v1/auth/logout", {
      method: "POST",
      skipAuthRefresh: true,
    });
    setAuth(null);
    setWorkspace(null);
    router.replace("/login");
  }, [router]);

  const hasPermission = useCallback(
    (permission: string) => Boolean(auth?.permissions.includes(permission)),
    [auth]
  );

  const hasAnyPermission = useCallback(
    (permissions: string[]) =>
      permissions.length === 0 ||
      Boolean(auth && permissions.some((code) => auth.permissions.includes(code))),
    [auth]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      auth,
      workspace,
      loading,
      switchingTenant,
      error,
      hasPermission,
      hasAnyPermission,
      switchTenant,
      refreshAuth,
      refreshWorkspace,
      logout,
    }),
    [
      auth,
      workspace,
      loading,
      switchingTenant,
      error,
      hasPermission,
      hasAnyPermission,
      switchTenant,
      refreshAuth,
      refreshWorkspace,
      logout,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside an AuthProvider.");
  }
  return ctx;
}
