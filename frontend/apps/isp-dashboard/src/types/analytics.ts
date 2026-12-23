// TypeScript contracts matching the backend Pydantic analytics schemas.
// Decimal money fields are serialized as JSON strings by Pydantic v2; numbers are also accepted.

export interface CustomerStatusBreakdown {
  total: number;
  active: number;
  suspended: number;
  closed: number;
  registered: number;
  guest: number;
}

export interface SubscriptionStatusBreakdown {
  total: number;
  active: number;
  suspended: number;
  expired: number;
  pending_activation: number;
  ready_for_first_use: number;
  scheduled: number;
  revoked: number;
  cancelled: number;
}

export interface CurrencyRevenueSummary {
  currency_code: string;
  confirmed_gross_revenue: number | string;
  refunds_total: number | string;
  net_revenue: number | string;
  confirmed_payment_count: number;
  refund_count: number;
  underpaid_settled_amount: number | string;
  overpayment_credit_amount: number | string;
}

export interface PaymentIntentStatusBreakdown {
  total: number;
  confirmed: number;
  pending_confirmation: number;
  failed: number;
  expired: number;
  reconciliation_required: number;
  created_or_initiating: number;
}

export interface DailyRevenuePoint {
  date: string; // ISO date string
  currency_code: string;
  confirmed_gross_revenue: number | string;
  refunds_total: number | string;
  net_revenue: number | string;
  confirmed_payment_count: number;
}

export interface DailyActivityPoint {
  date: string;
  new_customers: number;
  subscription_activations: number;
}

export interface AnalyticsOverviewResponse {
  tenant_id: string; // UUID string
  timezone: string;
  default_currency_code: string;
  window_start_date: string;
  window_end_date: string;
  generated_at: string; // ISO datetime
  customers: CustomerStatusBreakdown;
  subscriptions: SubscriptionStatusBreakdown;
  revenue_by_currency: CurrencyRevenueSummary[];
  payment_intents: PaymentIntentStatusBreakdown;
  open_reconciliations_count: number;
  daily_revenue_trends: DailyRevenuePoint[];
  daily_activity_trends: DailyActivityPoint[];
  definitions: Record<string, string>;
}
