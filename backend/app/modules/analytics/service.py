from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.tenant_context import VerifiedTenantContext, tenant_scoped_transaction
from app.modules.analytics.schemas import (
    AnalyticsOverviewResponse,
    CurrencyRevenueSummary,
    CustomerStatusBreakdown,
    DailyActivityPoint,
    DailyRevenuePoint,
    PaymentIntentStatusBreakdown,
    SubscriptionStatusBreakdown,
)
from app.modules.customers.models import Customer
from app.modules.payments.models import (
    Payment,
    PaymentAllocation,
    PaymentIntent,
    PaymentReconciliation,
    PaymentRefund,
)
from app.modules.subscriptions.models import Subscription
from app.modules.tenants.models import Tenant

CONFIRMED_SETTLEMENT_STATUSES = ("CONFIRMED", "OVERPAID")
TWO_DP = Decimal("0.00")


def _resolve_timezone(tz_name: str | None) -> tuple[str, ZoneInfo]:
    candidate = (tz_name or "UTC").strip() or "UTC"
    try:
        return candidate, ZoneInfo(candidate)
    except ZoneInfoNotFoundError:
        return "UTC", ZoneInfo("UTC")


def _to_decimal(val: Decimal | None) -> Decimal:
    return (val if val is not None else TWO_DP).quantize(TWO_DP)


def get_tenant_analytics_overview(
    session_factory: sessionmaker[Session],
    tenant_ctx: VerifiedTenantContext,
) -> AnalyticsOverviewResponse:
    """Compute authoritative, read-only SQL analytics for a single verified tenant."""
    with tenant_scoped_transaction(session_factory, tenant_ctx) as session:
        tenant = session.execute(
            select(Tenant).where(Tenant.id == tenant_ctx.tenant_id)
        ).scalar_one()

        tz_name, tz_info = _resolve_timezone(tenant.timezone)
        default_currency = tenant.currency_code or "KES"
        now_utc = datetime.now(UTC)
        today_local = now_utc.astimezone(tz_info).date()
        window_start_date = today_local - timedelta(days=29)
        window_start_utc = datetime.combine(
            window_start_date, time.min, tzinfo=tz_info
        ).astimezone(UTC)

        # 1. Distinct Customer counts (never joined to subscriptions/accounts)
        cust_status_rows = session.execute(
            select(Customer.status, Customer.customer_type, func.count(Customer.id))
            .where(Customer.tenant_id == tenant_ctx.tenant_id)
            .group_by(Customer.status, Customer.customer_type)
        ).all()

        cust_status_totals: dict[str, int] = {"ACTIVE": 0, "SUSPENDED": 0, "CLOSED": 0}
        cust_type_totals: dict[str, int] = {"REGISTERED": 0, "GUEST": 0}
        for c_status, c_type, cnt in cust_status_rows:
            cust_status_totals[c_status] = cust_status_totals.get(c_status, 0) + int(cnt)
            cust_type_totals[c_type] = cust_type_totals.get(c_type, 0) + int(cnt)
        total_customers = sum(cust_status_totals.values())

        customers_summary = CustomerStatusBreakdown(
            total=total_customers,
            active=cust_status_totals["ACTIVE"],
            suspended=cust_status_totals["SUSPENDED"],
            closed=cust_status_totals["CLOSED"],
            registered=cust_type_totals["REGISTERED"],
            guest=cust_type_totals["GUEST"],
        )

        # 2. Distinct Subscription counts
        sub_rows = session.execute(
            select(Subscription.status, func.count(Subscription.id))
            .where(Subscription.tenant_id == tenant_ctx.tenant_id)
            .group_by(Subscription.status)
        ).all()
        sub_totals: dict[str, int] = {
            "ACTIVE": 0,
            "SUSPENDED": 0,
            "EXPIRED": 0,
            "PENDING_ACTIVATION": 0,
            "READY_FOR_FIRST_USE": 0,
            "SCHEDULED": 0,
            "REVOKED": 0,
            "CANCELLED": 0,
        }
        for s_status, cnt in sub_rows:
            sub_totals[s_status] = sub_totals.get(s_status, 0) + int(cnt)

        subscriptions_summary = SubscriptionStatusBreakdown(
            total=sum(sub_totals.values()),
            active=sub_totals["ACTIVE"],
            suspended=sub_totals["SUSPENDED"],
            expired=sub_totals["EXPIRED"],
            pending_activation=sub_totals["PENDING_ACTIVATION"],
            ready_for_first_use=sub_totals["READY_FOR_FIRST_USE"],
            scheduled=sub_totals["SCHEDULED"],
            revoked=sub_totals["REVOKED"],
            cancelled=sub_totals["CANCELLED"],
        )

        # 3. Payment Intents breakdown (non-revenue operational funnel)
        pi_rows = session.execute(
            select(PaymentIntent.status, func.count(PaymentIntent.id))
            .where(PaymentIntent.tenant_id == tenant_ctx.tenant_id)
            .group_by(PaymentIntent.status)
        ).all()
        pi_totals: dict[str, int] = {}
        for pi_status, cnt in pi_rows:
            pi_totals[pi_status] = pi_totals.get(pi_status, 0) + int(cnt)

        payment_intents_summary = PaymentIntentStatusBreakdown(
            total=sum(pi_totals.values()),
            confirmed=pi_totals.get("CONFIRMED", 0),
            pending_confirmation=pi_totals.get("PENDING_CONFIRMATION", 0),
            failed=pi_totals.get("FAILED", 0),
            expired=pi_totals.get("EXPIRED", 0),
            reconciliation_required=pi_totals.get("RECONCILIATION_REQUIRED", 0),
            created_or_initiating=pi_totals.get("CREATED", 0) + pi_totals.get("INITIATING", 0),
        )

        # 4. Open payment reconciliations count
        open_reconciliations_count = int(
            session.execute(
                select(func.count(PaymentReconciliation.id)).where(
                    PaymentReconciliation.tenant_id == tenant_ctx.tenant_id,
                    PaymentReconciliation.status == "OPEN",
                )
            ).scalar_one()
            or 0
        )

        # 5. Authoritative Confirmed Revenue, Underpaid Settled, Overpayment Credit, and Refunds
        #    grouped strictly by currency_code (never silently summing different currencies).
        payment_rows = session.execute(
            select(
                Payment.currency_code,
                Payment.settlement_status,
                func.coalesce(func.sum(Payment.amount), TWO_DP),
                func.count(Payment.id),
            )
            .where(Payment.tenant_id == tenant_ctx.tenant_id)
            .group_by(Payment.currency_code, Payment.settlement_status)
        ).all()

        gross_by_curr: dict[str, Decimal] = {}
        gross_count_by_curr: dict[str, int] = {}
        underpaid_by_curr: dict[str, Decimal] = {}
        for curr, s_status, amt, cnt in payment_rows:
            if s_status in CONFIRMED_SETTLEMENT_STATUSES:
                gross_by_curr[curr] = gross_by_curr.get(curr, TWO_DP) + _to_decimal(amt)
                gross_count_by_curr[curr] = gross_count_by_curr.get(curr, 0) + int(cnt)
            elif s_status == "UNDERPAID":
                underpaid_by_curr[curr] = underpaid_by_curr.get(curr, TWO_DP) + _to_decimal(amt)

        refund_rows = session.execute(
            select(
                PaymentRefund.currency_code,
                func.coalesce(func.sum(PaymentRefund.amount), TWO_DP),
                func.count(PaymentRefund.id),
            )
            .where(
                PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                PaymentRefund.status != "FAILED",
            )
            .group_by(PaymentRefund.currency_code)
        ).all()
        refunds_by_curr: dict[str, Decimal] = {}
        refund_count_by_curr: dict[str, int] = {}
        for curr, amt, cnt in refund_rows:
            refunds_by_curr[curr] = _to_decimal(amt)
            refund_count_by_curr[curr] = int(cnt)

        credit_rows = session.execute(
            select(
                PaymentAllocation.currency_code,
                func.coalesce(func.sum(PaymentAllocation.amount), TWO_DP),
            )
            .where(
                PaymentAllocation.tenant_id == tenant_ctx.tenant_id,
                PaymentAllocation.allocation_type == "OVERPAYMENT_CREDIT",
            )
            .group_by(PaymentAllocation.currency_code)
        ).all()
        credit_by_curr: dict[str, Decimal] = {curr: _to_decimal(amt) for curr, amt in credit_rows}

        all_currencies = sorted(
            set(gross_by_curr)
            | set(underpaid_by_curr)
            | set(refunds_by_curr)
            | set(credit_by_curr)
        )
        if not all_currencies:
            all_currencies = [default_currency]
        elif default_currency in all_currencies:
            all_currencies.remove(default_currency)
            all_currencies.insert(0, default_currency)

        revenue_by_currency: list[CurrencyRevenueSummary] = []
        for curr in all_currencies:
            gross = _to_decimal(gross_by_curr.get(curr, TWO_DP))
            refunds = _to_decimal(refunds_by_curr.get(curr, TWO_DP))
            revenue_by_currency.append(
                CurrencyRevenueSummary(
                    currency_code=curr,
                    confirmed_gross_revenue=gross,
                    refunds_total=refunds,
                    net_revenue=(gross - refunds).quantize(TWO_DP),
                    confirmed_payment_count=gross_count_by_curr.get(curr, 0),
                    refund_count=refund_count_by_curr.get(curr, 0),
                    underpaid_settled_amount=_to_decimal(underpaid_by_curr.get(curr, TWO_DP)),
                    overpayment_credit_amount=_to_decimal(credit_by_curr.get(curr, TWO_DP)),
                )
            )

        # 6. Rolling 30-day Daily Revenue Trends in tenant timezone
        pay_local_day = func.date(func.timezone(tz_name, Payment.received_at))
        daily_pay_rows = session.execute(
            select(
                pay_local_day.label("day"),
                Payment.currency_code,
                func.coalesce(func.sum(Payment.amount), TWO_DP),
                func.count(Payment.id),
            )
            .where(
                Payment.tenant_id == tenant_ctx.tenant_id,
                Payment.settlement_status.in_(CONFIRMED_SETTLEMENT_STATUSES),
                Payment.received_at >= window_start_utc,
            )
            .group_by(pay_local_day, Payment.currency_code)
        ).all()

        ref_local_day = func.date(func.timezone(tz_name, PaymentRefund.created_at))
        daily_ref_rows = session.execute(
            select(
                ref_local_day.label("day"),
                PaymentRefund.currency_code,
                func.coalesce(func.sum(PaymentRefund.amount), TWO_DP),
            )
            .where(
                PaymentRefund.tenant_id == tenant_ctx.tenant_id,
                PaymentRefund.status != "FAILED",
                PaymentRefund.created_at >= window_start_utc,
            )
            .group_by(ref_local_day, PaymentRefund.currency_code)
        ).all()

        daily_gross_map: dict[tuple[date, str], tuple[Decimal, int]] = {}
        for day_val, curr, amt, cnt in daily_pay_rows:
            if day_val is not None:
                daily_gross_map[(day_val, curr)] = (_to_decimal(amt), int(cnt))

        daily_ref_map: dict[tuple[date, str], Decimal] = {}
        for day_val, curr, amt in daily_ref_rows:
            if day_val is not None:
                daily_ref_map[(day_val, curr)] = _to_decimal(amt)

        window_dates = [window_start_date + timedelta(days=i) for i in range(30)]
        daily_revenue_trends: list[DailyRevenuePoint] = []
        for curr in all_currencies:
            for d in window_dates:
                gross_val, pay_cnt = daily_gross_map.get((d, curr), (TWO_DP, 0))
                ref_val = daily_ref_map.get((d, curr), TWO_DP)
                daily_revenue_trends.append(
                    DailyRevenuePoint(
                        date=d.isoformat(),
                        currency_code=curr,
                        confirmed_gross_revenue=gross_val,
                        refunds_total=ref_val,
                        net_revenue=(gross_val - ref_val).quantize(TWO_DP),
                        confirmed_payment_count=pay_cnt,
                    )
                )

        # 7. Rolling 30-day Daily Customer & Subscription Activation Trends
        cust_local_day = func.date(func.timezone(tz_name, Customer.created_at))
        daily_cust_rows = session.execute(
            select(cust_local_day.label("day"), func.count(Customer.id))
            .where(
                Customer.tenant_id == tenant_ctx.tenant_id,
                Customer.created_at >= window_start_utc,
            )
            .group_by(cust_local_day)
        ).all()
        daily_cust_map: dict[date, int] = {
            day_val: int(cnt) for day_val, cnt in daily_cust_rows if day_val is not None
        }

        sub_local_day = func.date(func.timezone(tz_name, Subscription.starts_at))
        daily_sub_rows = session.execute(
            select(sub_local_day.label("day"), func.count(Subscription.id))
            .where(
                Subscription.tenant_id == tenant_ctx.tenant_id,
                Subscription.starts_at.is_not(None),
                Subscription.starts_at >= window_start_utc,
            )
            .group_by(sub_local_day)
        ).all()
        daily_sub_map: dict[date, int] = {
            day_val: int(cnt) for day_val, cnt in daily_sub_rows if day_val is not None
        }

        daily_activity_trends = [
            DailyActivityPoint(
                date=d.isoformat(),
                new_customers=daily_cust_map.get(d, 0),
                subscription_activations=daily_sub_map.get(d, 0),
            )
            for d in window_dates
        ]

        return AnalyticsOverviewResponse(
            tenant_id=tenant_ctx.tenant_id,
            timezone=tz_name,
            default_currency_code=default_currency,
            window_start_date=window_start_date.isoformat(),
            window_end_date=today_local.isoformat(),
            generated_at=now_utc,
            customers=customers_summary,
            subscriptions=subscriptions_summary,
            revenue_by_currency=revenue_by_currency,
            payment_intents=payment_intents_summary,
            open_reconciliations_count=open_reconciliations_count,
            daily_revenue_trends=daily_revenue_trends,
            daily_activity_trends=daily_activity_trends,
            definitions={
                "confirmed_gross_revenue": (
                    "Sum of immutable Payment.amount where settlement_status IN "
                    "('CONFIRMED', 'OVERPAID'); excludes pending/failed PaymentIntents and "
                    "UNDERPAID shortfall payments."
                ),
                "refunds_total": (
                    "Sum of PaymentRefund.amount where status != 'FAILED' (RECORDED and COMPLETED)."
                ),
                "net_revenue": "confirmed_gross_revenue - refunds_total per currency_code.",
                "customers_vs_subscriptions": (
                    "Customers count distinct subscriber profiles; subscriptions count distinct "
                    "service entitlements."
                ),
            },
        )
