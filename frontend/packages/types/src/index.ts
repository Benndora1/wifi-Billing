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

// ---------------------------------------------------------------------------
// Subscriptions, Provisioning Jobs, Disconnects & Anomalies (M10)
// ---------------------------------------------------------------------------

export interface Subscription {
  id: string;
  tenant_id: string;
  customer_id: string;
  network_account_id: string;
  package_snapshot_id: string;
  status: string;
  validity_start_policy: string;
  scheduled_start_at: string | null;
  starts_at: string | null;
  expires_at: string | null;
  activation_deadline_at: string | null;
  data_allowance_bytes: number | null;
  data_used_bytes: number;
  suspended_at: string | null;
  expired_at: string | null;
  revoked_at: string | null;
  status_reason: string | null;
  created_at: string;
}

export interface ProvisioningJob {
  id: string;
  tenant_id: string;
  subscription_id: string;
  network_session_id: string | null;
  job_type: string;
  status: string;
  idempotency_key: string;
  step_state_json: Record<string, unknown>;
  attempts: number;
  max_attempts: number;
  next_retry_at: string | null;
  last_error: string | null;
  result_json: Record<string, unknown>;
  created_at: string;
}

export interface DisconnectAttempt {
  id: string;
  tenant_id: string;
  provisioning_job_id: string | null;
  subscription_id: string;
  router_id: string;
  acct_session_id: string;
  framed_ip_address: string | null;
  outcome: string;
  latency_ms: number | null;
  error_code: string | null;
  created_at: string;
}

export interface AccountingAnomaly {
  id: string;
  tenant_id: string;
  router_id: string;
  subscription_id: string | null;
  network_session_id: string | null;
  anomaly_type: string;
  resolution_status: string;
  details_json: Record<string, unknown>;
  resolution_notes: string | null;
  resolved_by_user_id: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface AnomalyResolvePayload {
  resolution_status: "RESOLVED" | "DISMISSED";
  resolution_notes: string;
}

export interface RefundAllocationItem {
  payment_allocation_id: string;
  amount: string;
}

export interface AllocatedRefundCreatePayload {
  refund_type: "FULL_REFUND" | "PARTIAL_REFUND" | "PROVIDER_REVERSAL";
  reason: string;
  provider_reference?: string | null;
  allocations: RefundAllocationItem[];
}

export interface AllocatedRefundResult {
  refund_id: string;
  payment_id: string;
  refund_type: string;
  total_amount: string;
  currency_code: string;
  status: string;
  affected_subscription_ids: string[];
}

// ---------------------------------------------------------------------------
// Payments, M-Pesa Gateways, Allocations, Refunds & Reconciliations (M9)
// ---------------------------------------------------------------------------

export interface GatewayAccount {
  id: string;
  tenant_id: string;
  provider_code: string;
  environment: string;
  shortcode: string;
  shortcode_type: string;
  callback_base_url: string;
  key_version: number;
  is_active: boolean;
  created_at: string;
}

export interface GatewayAccountCreatePayload {
  provider_code: "MPESA_DARAJA";
  environment: "SANDBOX" | "PRODUCTION";
  shortcode: string;
  shortcode_type: "PAYBILL" | "TILL";
  callback_base_url: string;
  consumer_key: string;
  consumer_secret: string;
  passkey: string;
}

export interface GatewayAccountCreated extends GatewayAccount {
  /** One-time callback URL containing secret; treat as ephemeral and never persist to storage. */
  callback_url: string;
}

export interface StkPushInitiatePayload {
  gateway_account_id: string;
  customer_id?: string | null;
  internet_package_id?: string | null;
  expected_amount: string;
  currency_code: string;
  payer_phone_e164: string;
  description?: string;
}

export interface PaymentIntent {
  id: string;
  tenant_id: string;
  gateway_account_id: string;
  customer_id: string | null;
  package_snapshot_id: string | null;
  idempotency_key: string;
  internal_reference: string;
  expected_amount: string;
  currency_code: string;
  payer_phone_e164: string;
  provider_code: string;
  provider_checkout_request_id: string | null;
  provider_merchant_request_id: string | null;
  status: string;
  failure_reason: string | null;
  expires_at: string;
  created_at: string;
}

export interface PaymentRecord {
  id: string;
  tenant_id: string;
  payment_intent_id: string | null;
  gateway_account_id: string;
  customer_id: string | null;
  provider_code: string;
  provider_transaction_ref: string;
  callback_receipt_number: string | null;
  receipt_verification_status: string;
  amount: string;
  currency_code: string;
  payer_phone_e164: string | null;
  settlement_status: string;
  received_at: string;
  created_at: string;
}

export interface PaymentAllocation {
  id: string;
  tenant_id: string;
  payment_id: string;
  customer_id: string | null;
  allocation_type: string;
  amount: string;
  currency_code: string;
  target_resource_type: string | null;
  target_resource_id: string | null;
  notes: string | null;
  created_at: string;
}

export interface PaymentReconciliation {
  id: string;
  tenant_id: string;
  payment_intent_id: string | null;
  payment_id: string | null;
  reconciliation_type: string;
  status: string;
  discrepancy_amount: string | null;
  currency_code: string;
  reason: string;
  resolved_by_user_id: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface ManualReconciliationPayload {
  reconciliation_id?: string | null;
  payment_intent_id?: string | null;
  payment_id?: string | null;
  status: "OPEN" | "RESOLVED" | "DISPUTED";
  discrepancy_amount?: string | null;
  currency_code: string;
  reason: string;
}

export interface PaymentRefundCreatePayload {
  refund_type: "FULL_REFUND" | "PARTIAL_REFUND" | "PROVIDER_REVERSAL";
  amount: string;
  reason: string;
  provider_reference?: string | null;
}

export interface PaymentRefund {
  id: string;
  tenant_id: string;
  payment_id: string;
  refund_type: string;
  amount: string;
  currency_code: string;
  reason: string;
  status: string;
  provider_reference: string | null;
  approved_by_user_id: string | null;
  created_at: string;
}

export interface PaymentOutboxEvent {
  id: string;
  tenant_id: string;
  event_type: string;
  aggregate_type: string;
  aggregate_id: string;
  payload_json: Record<string, unknown>;
  status: string;
  attempts: number;
  next_attempt_at: string | null;
  published_at: string | null;
  created_at: string;
}
