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

export interface PublicPortalPackage {
  id: string;
  code: string;
  name: string;
  description: string | null;
  package_type: string;
  price: string;
  currency_code: string;
  validity_minutes: number | null;
  data_allowance_mb: number | null;
  is_unlimited: boolean;
  fair_usage_policy: string | null;
  concurrent_session_limit: number;
  download_kbps: number;
  upload_kbps: number;
}

export interface PublicPortalConfig {
  tenant_slug: string;
  brand_name: string;
  primary_color: string;
  logo_url: string | null;
  portal_welcome_message: string | null;
  support_email: string | null;
  support_phone_e164: string | null;
  currency_code: string;
  packages: PublicPortalPackage[];
}

export interface VoucherRedeemResponse {
  hotspot_username: string;
  hotspot_password: string;
  package_name: string;
  rate_limit: string;
  session_timeout_seconds: number | null;
  expires_at: string | null;
  message: string;
}

// ---------------------------------------------------------------------------
// Operational Monitoring, Network & Reconciliation Summaries (M11.3–M11.6)
// ---------------------------------------------------------------------------

export interface CoaWindowSummary {
  window_hours: number;
  window_start: string;
  window_end: string;
  total_attempts: number;
  acked: number;
  naked: number;
  timed_out: number;
  network_blocked: number;
  error: number;
  ack_rate_pct: number | null;
  avg_latency_ms: number | null;
}

export interface SiteHealthSummaryItem {
  site_id: string | null;
  site_name: string;
  site_code: string | null;
  site_status: string | null;
  total_routers: number;
  online: number;
  degraded: number;
  offline: number;
  registered: number;
  maintenance: number;
  stale_health_checks: number;
}

export interface NetworkFleetSummary {
  tenant_id: string;
  evaluated_at: string;
  overall_status: "HEALTHY" | "DEGRADED" | "UNAVAILABLE";
  total_routers: number;
  online_routers: number;
  degraded_routers: number;
  offline_routers: number;
  registered_routers: number;
  maintenance_routers: number;
  stale_health_check_routers: number;
  resource_pressure_routers: number;
  active_sessions: number;
  suspected_stale_sessions: number;
  suspected_stale_session_threshold_seconds: number;
  open_accounting_anomalies: number;
  coa_summary: CoaWindowSummary;
  sites: SiteHealthSummaryItem[];
}

export interface MonitoredRouterItem {
  router_id: string;
  name: string;
  vendor: string;
  site_id: string | null;
  site_name: string | null;
  nas_identifier: string;
  status: string;
  is_unhealthy: boolean;
  health_check_stale: boolean;
  last_seen_at: string | null;
  last_health_check_at: string | null;
  last_health_error: string | null;
  latest_latency_ms: number | null;
  latest_cpu_load_pct: number | null;
  latest_memory_used_pct: number | null;
  latest_uptime_seconds: number | null;
  cpu_pressure: boolean;
  memory_pressure: boolean;
  latency_pressure: boolean;
  active_sessions: number;
  suspected_stale_sessions: number;
  open_accounting_anomalies: number;
  coa_attempts_in_window: number;
  coa_failures_in_window: number;
}

export interface MonitoredRoutersPage {
  tenant_id: string;
  evaluated_at: string;
  total: number;
  limit: number;
  offset: number;
  items: MonitoredRouterItem[];
}

export interface ReconciliationRun {
  id: string;
  tenant_id: string;
  status: "RUNNING" | "COMPLETED" | "PARTIAL_FAILURE" | "FAILED";
  trigger_source: string;
  triggered_by_user_id: string | null;
  batch_size: number;
  started_at: string;
  last_progress_at: string;
  finished_at: string | null;
  rules_evaluated_json: string[];
  rules_failed_json: string[];
  records_inspected: number;
  findings_created: number;
  findings_updated: number;
  findings_reopened: number;
  error_summary: string | null;
}

export interface ReconciliationFinding {
  id: string;
  tenant_id: string;
  dedup_key: string;
  rule_code: string;
  classification: "DETERMINISTIC" | "POTENTIAL" | "INFORMATIONAL" | "REQUIRES_MANUAL_REVIEW";
  severity: "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";
  resource_type: string;
  resource_id: string;
  summary: string;
  evidence_json: Record<string, unknown>;
  expected_value: string | null;
  actual_value: string | null;
  currency_code: string | null;
  resolution_status: "OPEN" | "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED";
  resolution_notes: string | null;
  resolved_by_user_id: string | null;
  resolved_at: string | null;
  first_detected_at: string;
  last_detected_at: string;
  last_run_id: string | null;
  occurrence_count: number;
}

export interface ReconciliationSummary {
  tenant_id: string;
  evaluated_at: string;
  total_findings: number;
  open_findings: number;
  acknowledged_findings: number;
  resolved_findings: number;
  dismissed_findings: number;
  open_by_classification: Record<string, number>;
  open_by_severity: Record<string, number>;
  open_by_rule_code: Record<string, number>;
  latest_run: ReconciliationRun | null;
}

export interface JobsSummary {
  tenant_id: string;
  evaluated_at: string;
  total_jobs: number;
  pending: number;
  running: number;
  partial_retry: number;
  succeeded: number;
  failed: number;
  dead_letter: number;
  stuck_running: number;
  total_attempts: number;
  by_job_type: Record<string, number>;
}

export interface RecoverySummary {
  tenant_id: string;
  total_operations: number;
  by_status: Record<string, number>;
  by_action_type: Record<string, number>;
  circuit_breaker_open: boolean;
}

// ---------------------------------------------------------------------------
// Customers, Contacts, Network Accounts, Packages & Vouchers (M5 & M8)
// ---------------------------------------------------------------------------

export interface Customer {
  id: string;
  tenant_id: string;
  customer_code: string | null;
  full_name: string;
  primary_phone_e164: string | null;
  email: string | null;
  customer_type: "REGISTERED" | "GUEST" | string;
  status: string;
  notes: string | null;
  created_at: string;
}

export interface CustomerCreatePayload {
  full_name: string;
  customer_code?: string | null;
  primary_phone_e164?: string | null;
  email?: string | null;
  customer_type?: "REGISTERED" | "GUEST";
  notes?: string | null;
}

export interface CustomerContact {
  id: string;
  tenant_id: string;
  customer_id: string;
  contact_type: "PHONE" | "EMAIL" | "WHATSAPP" | "OTHER" | string;
  value: string;
  is_primary: boolean;
  created_at: string;
}

export interface CustomerContactCreatePayload {
  contact_type: "PHONE" | "EMAIL" | "WHATSAPP" | "OTHER";
  value: string;
  is_primary?: boolean;
}

export interface NetworkAccount {
  id: string;
  tenant_id: string;
  customer_id: string;
  site_id: string | null;
  account_type: "HOTSPOT" | "PPPOE" | string;
  username: string;
  status: string;
  created_at: string;
}

export interface NetworkAccountCreatePayload {
  account_type: "HOTSPOT" | "PPPOE";
  username: string;
  site_id?: string | null;
}

export interface BandwidthProfile {
  id: string;
  tenant_id: string;
  name: string;
  code: string;
  download_kbps: number;
  upload_kbps: number;
  burst_download_kbps: number | null;
  burst_upload_kbps: number | null;
  priority: number;
  status: string;
  created_at: string;
}

export interface BandwidthProfileCreatePayload {
  name: string;
  code: string;
  download_kbps: number;
  upload_kbps: number;
  burst_download_kbps?: number | null;
  burst_upload_kbps?: number | null;
  priority?: number;
}

export interface BandwidthProfileUpdatePayload {
  name?: string;
  download_kbps?: number;
  upload_kbps?: number;
  burst_download_kbps?: number | null;
  burst_upload_kbps?: number | null;
  priority?: number;
  status?: "ACTIVE" | "ARCHIVED";
}

export interface InternetPackage {
  id: string;
  tenant_id: string;
  bandwidth_profile_id: string;
  name: string;
  code: string;
  description: string | null;
  package_type: "TIME_BASED" | "DATA_BASED" | "RECURRING" | "UNLIMITED" | string;
  price: string;
  currency_code: string;
  validity_minutes: number | null;
  validity_start_policy: string;
  data_allowance_mb: number | null;
  is_unlimited: boolean;
  fair_usage_policy: string | null;
  concurrent_session_limit: number;
  renewal_policy: string;
  version: number;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface InternetPackageCreatePayload {
  bandwidth_profile_id: string;
  name: string;
  code: string;
  description?: string | null;
  package_type: "TIME_BASED" | "DATA_BASED" | "RECURRING" | "UNLIMITED";
  price: string;
  currency_code?: string;
  validity_minutes?: number | null;
  validity_start_policy?: "PAYMENT_CONFIRMATION" | "FIRST_AUTHENTICATION" | "SCHEDULED_START";
  data_allowance_mb?: number | null;
  is_unlimited?: boolean;
  fair_usage_policy?: string | null;
  concurrent_session_limit?: number;
  renewal_policy?: "MANUAL" | "AUTO_RENEW" | "NON_RENEWABLE";
  status?: "DRAFT" | "ACTIVE" | "ARCHIVED";
}

export interface InternetPackageUpdatePayload {
  bandwidth_profile_id?: string;
  name?: string;
  description?: string | null;
  price?: string;
  validity_minutes?: number | null;
  validity_start_policy?: "PAYMENT_CONFIRMATION" | "FIRST_AUTHENTICATION" | "SCHEDULED_START";
  data_allowance_mb?: number | null;
  fair_usage_policy?: string | null;
  concurrent_session_limit?: number;
  renewal_policy?: "MANUAL" | "AUTO_RENEW" | "NON_RENEWABLE";
  status?: "DRAFT" | "ACTIVE" | "ARCHIVED";
}

export interface VoucherBatch {
  id: string;
  tenant_id: string;
  internet_package_id: string;
  package_snapshot_id: string;
  name: string;
  code_prefix: string;
  quantity: number;
  code_length: number;
  expires_at: string | null;
  status: string;
  created_at: string;
}

export interface VoucherBatchCreatePayload {
  internet_package_id: string;
  name: string;
  code_prefix?: string;
  quantity: number;
  code_length?: number;
  expires_at?: string | null;
}

export interface VoucherBatchCreateResponse {
  batch: VoucherBatch;
  /** One-time printable codes returned ONLY at creation time; never persist to browser storage. */
  printable_codes: string[];
}

export interface VoucherSummary {
  id: string;
  batch_id: string;
  code_hint: string;
  status: string;
  expires_at: string | null;
  redeemed_at: string | null;
  redeemed_network_account_id: string | null;
  created_at: string;
}
