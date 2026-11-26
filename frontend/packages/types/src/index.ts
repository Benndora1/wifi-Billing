export type ComponentState = "ok" | "unavailable";

export interface HealthChecks {
  database: ComponentState;
  redis: ComponentState;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  checks: HealthChecks;
}

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  is_platform_admin: boolean;
  email_verified: boolean;
}

export interface MembershipSummary {
  membership_id: string;
  tenant_id: string;
  tenant_name: string;
  tenant_slug: string;
  status: string;
  roles: string[];
}

export interface AuthState {
  user: UserProfile;
  session_id: string;
  active_tenant_id: string | null;
  active_membership_id: string | null;
  permissions: string[];
  memberships: MembershipSummary[];
}

export interface SessionSummary {
  id: string;
  active_tenant_id: string | null;
  ip_address: string | null;
  user_agent: string | null;
  last_seen_at: string;
  created_at: string;
  is_current: boolean;
}
