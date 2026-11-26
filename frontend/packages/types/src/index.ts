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

export interface SaasPlan {
  id: string;
  code: string;
  name: string;
  description: string | null;
  monthly_price: string;
  currency_code: string;
  max_routers: number;
  max_sites: number;
  max_active_subscribers: number;
  is_active: boolean;
}

export interface TenantSettings {
  brand_name: string | null;
  support_email: string | null;
  support_phone_e164: string | null;
  primary_color: string | null;
  logo_url: string | null;
  portal_welcome_message: string | null;
}

export interface TenantSubscription {
  id: string;
  saas_plan_id: string;
  plan_code: string;
  plan_name: string;
  status: string;
  starts_at: string;
  ends_at: string | null;
}

export interface TenantSummary {
  id: string;
  name: string;
  slug: string;
  country_code: string;
  currency_code: string;
  timezone: string;
  status: string;
  created_at: string;
  subscription: TenantSubscription | null;
}

export interface TenantWorkspace {
  tenant: TenantSummary;
  settings: TenantSettings;
  subscription: TenantSubscription | null;
}
