"use client";

import type { ReactNode } from "react";

import { useAuth } from "@/context/auth-context";

import { ForbiddenState } from "./error-banner";

export interface PermissionGateProps {
  /** Render children if user has ANY of these permissions. */
  anyOf?: string[];
  /** Restrict strictly to platform administrators. */
  platformAdminOnly?: boolean;
  /** Custom fallback; defaults to ForbiddenState when showForbidden=true, else null. */
  fallback?: ReactNode;
  showForbidden?: boolean;
  children: ReactNode;
}

/**
 * UI-level permission helper aligned with backend RBAC codes.
 * Note: Backend authorization and PostgreSQL FORCE RLS remain strictly authoritative.
 */
export function PermissionGate({
  anyOf,
  platformAdminOnly = false,
  fallback,
  showForbidden = false,
  children,
}: PermissionGateProps) {
  const { auth, hasAnyPermission } = useAuth();

  if (!auth) return null;

  const allowed = platformAdminOnly
    ? auth.user.is_platform_admin
    : !anyOf || anyOf.length === 0
      ? true
      : hasAnyPermission(anyOf);

  if (!allowed) {
    if (fallback !== undefined) return <>{fallback}</>;
    return showForbidden ? <ForbiddenState /> : null;
  }

  return <>{children}</>;
}
