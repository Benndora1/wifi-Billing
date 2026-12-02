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
  mpesa_enabled?: boolean;
  pesapal_enabled?: boolean;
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

export interface PortalStkPushRequest {
  internet_package_id: string;
  payer_phone_e164: string;
  mac_address?: string | null;
}

export type PortalIntentStatus =
  | "CREATED"
  | "INITIATING"
  | "PENDING_CONFIRMATION"
  | "CONFIRMED"
  | "FAILED"
  | "EXPIRED"
  | "RECONCILIATION_REQUIRED";

export interface PortalStkPushResponse {
  payment_intent_id: string;
  internal_reference: string;
  status: PortalIntentStatus | string;
  package_name: string;
  expected_amount: string;
  currency_code: string;
  expires_at: string;
  message: string;
  /** Ephemeral status polling token returned ONLY on initial creation; never persist to storage. */
  status_token: string | null;
  /** Ephemeral credential claim token returned ONLY on initial creation; never persist to storage. */
  claim_token: string | null;
}

export type PortalPaymentStatusValue =
  | "PENDING"
  | "CONFIRMED"
  | "PROVISIONING"
  | "ACTIVE"
  | "FAILED"
  | "RECONCILIATION_REQUIRED";

export interface PortalPaymentStatusResponse {
  payment_intent_id: string;
  portal_status: PortalPaymentStatusValue | string;
  package_name: string;
  expected_amount: string;
  currency_code: string;
  rate_limit: string | null;
  session_timeout_seconds: number | null;
  expires_at: string | null;
  credentials_ready: boolean;
  credentials_claimed: boolean;
  status_token_expires_at: string;
  message: string;
}

export interface PortalCredentialClaimResponse {
  hotspot_username: string;
  hotspot_password: string;
  package_name: string;
  rate_limit: string;
  session_timeout_seconds: number | null;
  expires_at: string | null;
  message: string;
}

export interface PortalPesapalCheckoutRequest {
  internet_package_id: string;
  payer_phone_e164?: string | null;
  payer_email?: string | null;
  mac_address?: string | null;
  link_login_only?: string | null;
  dst_url?: string | null;
}

export interface PortalPesapalCheckoutResponse {
  payment_intent_id: string;
  internal_reference: string;
  status: PortalIntentStatus | string;
  package_name: string;
  expected_amount: string;
  currency_code: string;
  redirect_url: string | null;
  accepted: boolean;
  ambiguous: boolean;
  expires_at: string;
  message: string;
  /** Ephemeral status polling token returned ONLY on initial creation. */
  status_token: string | null;
  /** Ephemeral credential claim token returned ONLY on initial creation. */
  claim_token: string | null;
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
  shortcode: string | null;
  shortcode_type: string | null;
  callback_base_url: string;
  provider_config_json?: Record<string, unknown> | null;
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
  dedup_key?: string | null;
  resolution_notes?: string | null;
  resolved_by_user_id: string | null;
  resolved_at: string | null;
  created_at: string;
}

export type ReconciliationUpdateStatus =
  | "INVESTIGATING"
  | "RESOLVED"
  | "DISMISSED"
  | "DISPUTED";

export interface ReconciliationUpdatePayload {
  status: ReconciliationUpdateStatus;
  resolution_notes?: string | null;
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

// ---------------------------------------------------------------------------
// Pesapal API 3.0 Gateway Onboarding, Readiness & Operations (M13.2–M13.3)
// ---------------------------------------------------------------------------

export interface PesapalGatewayCreatePayload {
  environment: "SANDBOX" | "PRODUCTION";
  consumer_key: string;
  consumer_secret: string;
  callback_base_url: string;
  ipn_notification_type?: "GET" | "POST";
  branch?: string | null;
  register_ipn_immediately?: boolean;
}

export interface PesapalCredentialRotatePayload {
  consumer_key: string;
  consumer_secret: string;
  validate_with_provider?: boolean;
}

export type PesapalGatewayReadinessStatus =
  | "CONFIGURATION_INCOMPLETE"
  | "CREDENTIALS_INVALID"
  | "IPN_REGISTRATION_MISSING"
  | "IPN_REGISTRATION_FAILED"
  | "SANDBOX_READY"
  | "PRODUCTION_PENDING_APPROVAL"
  | "PRODUCTION_READY";

export interface PesapalGatewayReadiness {
  gateway_account_id: string;
  environment: string;
  status: PesapalGatewayReadinessStatus | string;
  checkout_allowed: boolean;
  is_active: boolean;
  has_ipn_id: boolean;
  ipn_id: string | null;
  ipn_notification_type: string | null;
  ipn_last_error: string | null;
  production_approval_granted: boolean;
  key_version: number;
  reason: string;
}

export interface PesapalVerificationJob {
  id: string;
  tenant_id: string;
  gateway_account_id: string;
  payment_intent_id: string;
  provider_code: string;
  provider_checkout_id: string;
  status: string;
  attempts: number;
  max_attempts: number;
  next_attempt_at: string;
  claimed_at: string | null;
  claimed_by: string | null;
  lease_expires_at: string | null;
  last_error: string | null;
  last_provider_status: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PesapalVerificationJobCounts {
  PENDING: number;
  RUNNING: number;
  COMPLETED: number;
  FAILED: number;
  DEAD_LETTER: number;
  stale_running: number;
  last_completed_at: string | null;
}

export interface PesapalReconciliationCounts {
  OPEN: number;
  INVESTIGATING: number;
  RESOLVED: number;
  DISMISSED: number;
  DISPUTED: number;
}

export interface PesapalOperationsSummary {
  gateways: PesapalGatewayReadiness[];
  verification_jobs: PesapalVerificationJobCounts;
  reconciliations: PesapalReconciliationCounts;
  provider_reversals_count: number;
  last_reversal_at: string | null;
  production_approval_granted: boolean;
  verification_schedule_enabled: boolean;
}

// ---------------------------------------------------------------------------
// Network Sites, Routers, Diagnostics, Polling & FreeRADIUS (M6, M7, M11.5)
// ---------------------------------------------------------------------------

export interface NetworkSite {
  id: string;
  tenant_id: string;
  name: string;
  code: string;
  location_description: string | null;
  timezone: string | null;
  status: "ACTIVE" | "INACTIVE" | "MAINTENANCE";
  created_at: string;
}

export interface NetworkSiteCreatePayload {
  name: string;
  code: string;
  location_description?: string | null;
  timezone?: string | null;
}

export interface RouterCredentialMetadata {
  id: string;
  credential_type: string;
  username: string | null;
  key_version: number;
  is_active: boolean;
  rotated_at: string | null;
  created_at: string;
}

export interface RouterRecord {
  id: string;
  tenant_id: string;
  site_id: string | null;
  name: string;
  vendor: string;
  model: string | null;
  routeros_version: string | null;
  management_host: string;
  management_port: number;
  use_tls: boolean;
  identity_name: string | null;
  nas_identifier: string;
  nas_ip_address: string | null;
  coa_port: number;
  status: string;
  last_seen_at: string | null;
  last_health_check_at: string | null;
  last_health_error: string | null;
  created_at: string;
  active_credentials: RouterCredentialMetadata[];
}

export interface RouterRegisterPayload {
  name: string;
  vendor: "MIKROTIK";
  site_id?: string | null;
  model?: string | null;
  management_host: string;
  management_port: number;
  use_tls: boolean;
  identity_name?: string | null;
  nas_identifier: string;
  nas_ip_address?: string | null;
  coa_port: number;
  api_username: string;
  api_password: string;
  radius_shared_secret: string;
}

export interface RotateCredentialPayload {
  credential_type: "ROUTER_API" | "RADIUS_NAS_SECRET";
  username?: string | null;
  new_secret: string;
}

export interface RouterHealthMetric {
  id: string;
  router_id: string;
  status: string;
  latency_ms: number | null;
  cpu_load_pct: number | null;
  memory_used_pct: number | null;
  uptime_seconds: number | null;
  reported_identity: string | null;
  reported_version: string | null;
  error_message: string | null;
  checked_at: string;
}

export interface RouterMetricPoint {
  id: string;
  status: string;
  latency_ms: number | null;
  cpu_load_pct: number | null;
  memory_used_pct: number | null;
  uptime_seconds: number | null;
  reported_identity: string | null;
  reported_version: string | null;
  error_message: string | null;
  checked_at: string;
}

export interface RouterCredentialReadiness {
  has_api_credential: boolean;
  api_key_version: number | null;
  has_radius_nas_secret: boolean;
  radius_secret_key_version: number | null;
  has_radius_coa_secret: boolean;
  coa_secret_key_version: number | null;
  nas_synchronized: boolean;
  nas_sync_issue: string | null;
}

export interface RouterDiagnostics {
  tenant_id: string;
  evaluated_at: string;
  router_id: string;
  name: string;
  vendor: string;
  model: string | null;
  routeros_version: string | null;
  site_id: string | null;
  site_name: string | null;
  nas_identifier: string;
  nas_ip_address: string | null;
  status: string;
  health_check_stale: boolean;
  last_seen_at: string | null;
  last_health_check_at: string | null;
  last_health_error: string | null;
  consecutive_failures: number;
  cpu_pressure: boolean;
  memory_pressure: boolean;
  latency_pressure: boolean;
  avg_latency_ms: number | null;
  max_latency_ms: number | null;
  reboot_detected: boolean;
  reboot_detected_at: string | null;
  previous_uptime_seconds: number | null;
  current_uptime_seconds: number | null;
  active_sessions: number;
  suspected_stale_sessions: number;
  suspected_stale_session_threshold_seconds: number;
  open_accounting_anomalies: number;
  accounting_receipts_in_window: number;
  coa_summary: CoaWindowSummary;
  credential_readiness: RouterCredentialReadiness;
  recent_metrics: RouterMetricPoint[];
}

export interface RadiusOperationalSummary {
  tenant_id: string;
  evaluated_at: string;
  window_hours: number;
  total_non_maintenance_routers: number;
  nas_synchronized_routers: number;
  nas_unsynchronized_router_ids: string[];
  active_sessions: number;
  suspected_stale_sessions: number;
  suspected_stale_session_threshold_seconds: number;
  accounting_receipts_in_window: number;
  accounting_receipts_by_tier: Record<string, number>;
  last_accounting_event_at: string | null;
  open_accounting_anomalies: number;
  open_anomalies_by_type: Record<string, number>;
  coa_summary: CoaWindowSummary;
}

export interface RouterPollRequestPayload {
  batch_size: number;
  max_routers: number;
  max_concurrency: number;
}

export interface RouterPollItemResult {
  router_id: string;
  router_name: string;
  outcome:
    | "ONLINE"
    | "DEGRADED"
    | "OFFLINE"
    | "SKIPPED_IN_PROGRESS"
    | "SKIPPED_LOCK_UNAVAILABLE"
    | "ERROR";
  latency_ms: number | null;
  error: string | null;
}

export interface RouterPollSweepResult {
  tenant_id: string;
  started_at: string;
  finished_at: string;
  batch_size: number;
  max_routers: number;
  max_concurrency: number;
  total_eligible: number;
  polled: number;
  online: number;
  degraded: number;
  offline: number;
  skipped_in_progress: number;
  skipped_lock_unavailable: number;
  errors: number;
  truncated_by_limit: boolean;
  results: RouterPollItemResult[];
}

export interface RadiusNasSyncResult {
  nas_id: number;
  router_id: string;
  tenant_id: string;
  nasname: string;
  shortname: string;
  description: string | null;
}

export interface NetworkSession {
  id: string;
  tenant_id: string;
  router_id: string;
  network_account_id: string | null;
  acct_unique_id: string;
  acct_session_id: string;
  username: string;
  nas_ip_address: string;
  framed_ip_address: string | null;
  mac_address: string | null;
  status: string;
  started_at: string | null;
  last_interim_at: string | null;
  stopped_at: string | null;
  session_duration_seconds: number;
  input_octets: number;
  output_octets: number;
  termination_cause: string | null;
}

export interface UsageAggregate {
  id: string;
  tenant_id: string;
  network_account_id: string;
  period_date: string;
  total_input_octets: number;
  total_output_octets: number;
  total_session_seconds: number;
  session_count: number;
}

// ---------------------------------------------------------------------------
// Reconciliation & Bounded Recovery Operations (M11.3, M11.4, M11.6)
// ---------------------------------------------------------------------------

export interface ReconciliationRunCreatePayload {
  batch_size?: number;
  rule_groups?: ("payments" | "refunds" | "subscriptions" | "provisioning")[] | null;
}

export interface ReconciliationFindingReviewPayload {
  resolution_status: "OPEN" | "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED";
  resolution_notes?: string | null;
}

export interface RecoveryOperation {
  id: string;
  tenant_id: string;
  action_type: string;
  target_resource_type: string;
  target_resource_id: string;
  status: string;
  trigger_source: string;
  execution_epoch: number;
  attempts: number;
  max_attempts: number;
  next_retry_at: string | null;
  replay_generation: number;
  parent_operation_id: string | null;
  requested_by_user_id: string | null;
  approved_by_user_id: string | null;
  approved_at: string | null;
  reason: string;
  last_error: string | null;
  result_json: Record<string, unknown>;
  request_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface RecoveryEvent {
  id: string;
  tenant_id: string;
  recovery_operation_id: string | null;
  action_type: string;
  target_resource_type: string;
  target_resource_id: string;
  event_type: string;
  status_before: string | null;
  status_after: string | null;
  execution_epoch: number;
  attempt_number: number;
  replay_generation: number;
  actor_type: string;
  actor_user_id: string | null;
  error_message: string | null;
  details_json: Record<string, unknown>;
  request_id: string | null;
  created_at: string;
}

export interface RecoverySweepResult {
  tenant_id: string;
  supersession: Record<string, number>;
  detection: Record<string, unknown>;
  execution: Record<string, number>;
}

export interface RecoveryApprovalPayload {
  reason: string;
  execute_now?: boolean;
}

export interface StuckJobItem {
  resource_type: "provisioning_job" | "outbox_event";
  resource_id: string;
  job_type: string;
  status: string;
  reason: string;
  attempts: number;
  age_seconds: number;
  last_error: string | null;
  updated_at: string;
}

export interface StuckJobsReport {
  tenant_id: string;
  evaluated_at: string;
  stuck_threshold_seconds: number;
  outbox_delay_threshold_seconds: number;
  items: StuckJobItem[];
}

// ---------------------------------------------------------------------------
// Incident Management, Alerting & Shared NOC Inbox (M11.7.6 / M12.8)
// ---------------------------------------------------------------------------

export type IncidentSeverity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export type IncidentStatus =
  | "OPEN"
  | "ACKNOWLEDGED"
  | "INVESTIGATING"
  | "SUPPRESSED"
  | "RESOLVED"
  | "CLOSED";

export type IncidentSubsystem =
  | "HEALTH"
  | "WORKER"
  | "QUEUE"
  | "NETWORK"
  | "RADIUS"
  | "RECONCILIATION"
  | "RECOVERY";

export type AlertChannelType = "IN_APP" | "WEBHOOK" | "EMAIL" | "SMS";

export interface OperationalIncident {
  id: string;
  scope: "TENANT" | "PLATFORM";
  tenant_id: string | null;
  dedup_key: string;
  source_subsystem: string;
  category: string;
  resource_type: string;
  resource_id: string;
  severity: IncidentSeverity;
  status: IncidentStatus;
  title: string;
  summary: string;
  evidence_json: Record<string, unknown>;
  occurrence_count: number;
  first_detected_at: string;
  last_seen_at: string;
  clear_observation_count: number;
  last_clear_observed_at: string | null;
  ack_sla_due_at: string | null;
  resolve_sla_due_at: string | null;
  escalation_level: number;
  acknowledged_at: string | null;
  acknowledged_by_user_id: string | null;
  assigned_to_user_id: string | null;
  resolved_at: string | null;
  resolved_by_user_id: string | null;
  resolution_notes: string | null;
  closed_at: string | null;
  closed_by_user_id: string | null;
  suppressed_until: string | null;
  parent_incident_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface IncidentEvent {
  id: string;
  scope: "TENANT" | "PLATFORM";
  tenant_id: string | null;
  incident_id: string;
  event_type: string;
  status_before: string | null;
  status_after: string | null;
  actor_type: string;
  actor_user_id: string | null;
  reason: string | null;
  details_json: Record<string, unknown>;
  request_id: string | null;
  created_at: string;
}

export interface ScopedIncidentSuppressPayload {
  source_subsystem: IncidentSubsystem;
  suppressed_until: string;
  reason: string;
  resource_type?: string | null;
  resource_id?: string | null;
  max_items?: number;
}

export interface ScopedIncidentSuppressResult {
  tenant_id: string;
  source_subsystem: string;
  resource_type: string | null;
  resource_id: string | null;
  suppressed_count: number;
  incident_ids: string[];
  truncated: boolean;
}

export interface AlertChannel {
  id: string;
  scope: "TENANT" | "PLATFORM";
  tenant_id: string | null;
  name: string;
  channel_type: AlertChannelType;
  is_enabled: boolean;
  min_severity: IncidentSeverity;
  subsystems_json: string[];
  config_json: Record<string, unknown>;
  has_secret: boolean;
  secret_key_version: number | null;
  secret_purpose: string | null;
  created_by_user_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface AlertChannelCreatePayload {
  name: string;
  channel_type: AlertChannelType;
  min_severity?: IncidentSeverity;
  subsystems?: IncidentSubsystem[] | null;
  config_json?: Record<string, unknown> | null;
  /** Write-only secret; never persisted to browser storage and wiped from memory after submit. */
  secret?: string | null;
  is_enabled?: boolean;
}

export interface AlertChannelUpdatePayload {
  name?: string | null;
  min_severity?: IncidentSeverity | null;
  subsystems?: IncidentSubsystem[] | null;
  config_json?: Record<string, unknown> | null;
  /** Write-only secret rotation value; cleared from memory after submit. */
  secret?: string | null;
  is_enabled?: boolean | null;
}

export interface IncidentNotification {
  id: string;
  scope: "TENANT" | "PLATFORM";
  tenant_id: string | null;
  incident_id: string;
  channel_id: string;
  event_type: string;
  idempotency_key: string;
  status: string;
  payload_json: Record<string, unknown>;
  attempts: number;
  max_attempts: number;
  next_attempt_at: string;
  delivery_epoch: number;
  last_http_status: number | null;
  last_error: string | null;
  sent_at: string | null;
  read_at: string | null;
  read_by_user_id: string | null;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// RADIUS Account Sync & Immutable Package Snapshots (M14.5)
// ---------------------------------------------------------------------------

export interface RadiusAccountSyncPayload {
  /** Write-only network password; wiped from UI state immediately on submit/close. */
  network_password: string;
  password_attribute?: "Cleartext-Password" | "NT-Password";
  bandwidth_profile_id?: string | null;
  session_timeout_seconds?: number | null;
  idle_timeout_seconds?: number | null;
  simultaneous_use?: number;
  expires_at?: string | null;
  framed_ip_address?: string | null;
}

export interface RadiusAccountSyncResult {
  network_account_id: string;
  username: string;
  authorized: boolean;
  rate_limit: string | null;
  check_attributes_count: number;
  reply_attributes_count: number;
}

export interface PackageSnapshot {
  id: string;
  tenant_id: string;
  internet_package_id: string;
  package_version: number;
  package_name: string;
  package_code: string;
  package_type: string;
  price: string;
  currency_code: string;
  validity_minutes: number | null;
  validity_start_policy: string;
  data_allowance_mb: number | null;
  is_unlimited: boolean;
  fair_usage_policy: string | null;
  concurrent_session_limit: number;
  renewal_policy: string;
  bandwidth_profile_id: string;
  bandwidth_profile_code: string;
  download_kbps: number;
  upload_kbps: number;
  burst_download_kbps: number | null;
  burst_upload_kbps: number | null;
  snapshot_json: Record<string, unknown>;
  created_at: string;
}

// ---------------------------------------------------------------------------
// Platform Admin, SaaS Plans, Workers, Queues & Staff Invitations (M14.6)
// ---------------------------------------------------------------------------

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
  features_json: Record<string, unknown>;
  is_active: boolean;
}

export interface SaasPlanCreatePayload {
  code: string;
  name: string;
  description?: string | null;
  monthly_price: string;
  currency_code: string;
  max_routers: number;
  max_sites: number;
  max_active_subscribers: number;
  features_json?: Record<string, unknown>;
}

export interface TenantOnboardPayload {
  name: string;
  slug: string;
  country_code: string;
  currency_code: string;
  timezone: string;
  saas_plan_code: string;
  subscription_status: "TRIAL" | "ACTIVE";
  owner_email: string;
  owner_full_name?: string | null;
  /** Write-only optional initial password; cleared immediately from UI state. */
  owner_password?: string | null;
  support_email?: string | null;
  support_phone_e164?: string | null;
}

export interface TenantStatusUpdatePayload {
  status: "PENDING" | "ACTIVE" | "SUSPENDED" | "CLOSED";
  reason: string;
}

export interface TenantSubscriptionUpdatePayload {
  saas_plan_code: string;
  status: "TRIAL" | "ACTIVE" | "PAST_DUE" | "SUSPENDED" | "CANCELLED";
  reason: string;
}

export interface WorkerHeartbeat {
  id: string;
  worker_name: string;
  worker_type: string;
  hostname: string;
  pid: number;
  status: string;
  liveness_status: "ALIVE" | "LONG_RUNNING" | "STALE" | "STOPPED";
  execution_health: "HEALTHY" | "DEGRADED" | "UNHEALTHY";
  heartbeat_age_seconds: number;
  started_at: string;
  last_heartbeat_at: string;
  last_successful_cycle_at: string | null;
  current_task: string | null;
  current_task_started_at: string | null;
  last_cycle_duration_ms: number | null;
  last_processed_count: number;
  consecutive_failures: number;
  last_error: string | null;
}

export interface QueueChannelMetrics {
  queue_name: string;
  pending: number;
  processing: number;
  failed: number;
  dead_letter: number;
  oldest_pending_age_seconds: number | null;
  total_retries: number;
  avg_latency_ms: number | null;
  extra: Record<string, number>;
}

export interface TenantQueuesReport {
  tenant_id: string;
  evaluated_at: string;
  queues: QueueChannelMetrics[];
}

export interface InvitationCreatePayload {
  email: string;
  role_code: string;
}

export interface InvitationResult {
  id: string;
  tenant_id: string;
  email: string;
  role_id: string;
  status: string;
  expires_at: string;
  dev_invitation_token?: string | null;
}
