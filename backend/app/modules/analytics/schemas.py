from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class CustomerStatusBreakdown(BaseModel):
    total: int
    active: int
    suspended: int
    closed: int
    registered: int
    guest: int


class SubscriptionStatusBreakdown(BaseModel):
    total: int
    active: int
    suspended: int
    expired: int
    pending_activation: int
    ready_for_first_use: int
    scheduled: int
    revoked: int
    cancelled: int


class CurrencyRevenueSummary(BaseModel):
    currency_code: str
    confirmed_gross_revenue: Decimal
    refunds_total: Decimal
    net_revenue: Decimal
    confirmed_payment_count: int
    refund_count: int
    underpaid_settled_amount: Decimal
    overpayment_credit_amount: Decimal


class PaymentIntentStatusBreakdown(BaseModel):
    total: int
    confirmed: int
    pending_confirmation: int
    failed: int
    expired: int
    reconciliation_required: int
    created_or_initiating: int


class DailyRevenuePoint(BaseModel):
    date: str
    currency_code: str
    confirmed_gross_revenue: Decimal
    refunds_total: Decimal
    net_revenue: Decimal
    confirmed_payment_count: int


class DailyActivityPoint(BaseModel):
    date: str
    new_customers: int
    subscription_activations: int


class AnalyticsOverviewResponse(BaseModel):
    tenant_id: UUID
    timezone: str
    default_currency_code: str
    window_start_date: str
    window_end_date: str
    generated_at: datetime
    customers: CustomerStatusBreakdown
    subscriptions: SubscriptionStatusBreakdown
    revenue_by_currency: list[CurrencyRevenueSummary] = Field(default_factory=list)
    payment_intents: PaymentIntentStatusBreakdown
    open_reconciliations_count: int
    daily_revenue_trends: list[DailyRevenuePoint] = Field(default_factory=list)
    daily_activity_trends: list[DailyActivityPoint] = Field(default_factory=list)
    definitions: dict[str, str] = Field(default_factory=dict)
