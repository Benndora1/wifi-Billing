import type { PaymentRecord, Subscription } from "@wiflow/types";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { AnalyticsOverviewResponse } from "@/types/analytics";

import { AnalyticsKpiCards } from "./AnalyticsKpiCards";
import { ExpiringSoonWidget, RecentPaymentsWidget } from "./ExecutiveWidgets";

const ANALYTICS_SAMPLE: AnalyticsOverviewResponse = {
  tenant_id: "t-1",
  timezone: "Africa/Nairobi",
  default_currency_code: "KES",
  window_start_date: "2026-11-02",
  window_end_date: "2026-12-01",
  generated_at: "2026-12-01T12:00:00Z",
  customers: {
    total: 150,
    active: 120,
    suspended: 15,
    closed: 15,
    registered: 140,
    guest: 10,
  },
  subscriptions: {
    total: 100,
    active: 70,
    suspended: 10,
    expired: 15,
    pending_activation: 3,
    ready_for_first_use: 2,
    scheduled: 0,
    revoked: 0,
    cancelled: 0,
  },
  revenue_by_currency: [
    {
      currency_code: "KES",
      confirmed_gross_revenue: 95000,
      refunds_total: 5000,
      net_revenue: 90000,
      confirmed_payment_count: 85,
      refund_count: 2,
      underpaid_settled_amount: 0,
      overpayment_credit_amount: 0,
    },
    {
      currency_code: "UGX",
      confirmed_gross_revenue: 400000,
      refunds_total: 0,
      net_revenue: 400000,
      confirmed_payment_count: 10,
      refund_count: 0,
      underpaid_settled_amount: 0,
      overpayment_credit_amount: 0,
    },
  ],
  payment_intents: {
    total: 110,
    confirmed: 95,
    pending_confirmation: 5,
    failed: 8,
    expired: 2,
    reconciliation_required: 0,
    created_or_initiating: 0,
  },
  open_reconciliations_count: 2,
  daily_revenue_trends: Array.from({ length: 10 }).map((_, idx) => ({
    date: `2026-11-${String(20 + idx).padStart(2, "0")}`,
    currency_code: "KES",
    confirmed_gross_revenue: 10000 + idx * 500,
    refunds_total: 0,
    net_revenue: 10000 + idx * 500,
    confirmed_payment_count: 10,
  })),
  daily_activity_trends: [
    { date: "2026-11-29", new_customers: 4, subscription_activations: 6 },
  ],
  definitions: {},
};

describe("M14.4 Executive Dashboard Analytics & Widgets", () => {
  it("renders Revenue Overview AreaTrendChart with Week/Month toggle, disabled Year button, and Subscriber Status DonutChart", async () => {
    const user = userEvent.setup();
    render(<AnalyticsKpiCards data={ANALYTICS_SAMPLE} />);

    // Subscriber Status DonutChart
    expect(
      screen.getByRole("img", { name: /Subscriber Status/i })
    ).toBeInTheDocument();
    expect(screen.getByText("(70%)")).toBeInTheDocument();

    // Revenue Overview AreaTrendChart
    expect(
      screen.getByRole("img", { name: /Revenue Overview \(KES\)/i })
    ).toBeInTheDocument();

    const weekBtn = screen.getByRole("button", { name: "Week (7D)" });
    const monthBtn = screen.getByRole("button", { name: "Month (30D)" });
    const yearBtn = screen.getByRole("button", { name: "Year (N/A)" });
    expect(monthBtn).toHaveAttribute("aria-pressed", "true");
    expect(yearBtn).toBeDisabled();

    await user.click(weekBtn);
    expect(weekBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText(/Authoritative 7-day daily settlements/i)).toBeInTheDocument();

    // Switching currency updates chart without mixing currencies
    await user.selectOptions(
      screen.getByLabelText("Revenue chart currency"),
      "UGX"
    );
    expect(screen.getByText(/Revenue Overview \(UGX\)/i)).toBeInTheDocument();
  });

  it("renders ExpiringSoonWidget with 14-day filtering, renewal navigation, and loading/empty/error states", async () => {
    const user = userEvent.setup();
    const nowMs = new Date("2026-12-01T12:00:00Z").getTime();
    const onRetry = vi.fn();

    const subs: Subscription[] = [
      {
        id: "sub-soon-1111",
        tenant_id: "t-1",
        customer_id: "c-1",
        network_account_id: "na-1",
        package_snapshot_id: "ps-1",
        status: "ACTIVE",
        validity_start_policy: "PAYMENT_CONFIRMATION",
        scheduled_start_at: null,
        starts_at: "2026-11-01T12:00:00Z",
        expires_at: "2026-12-03T12:00:00Z", // 2 days left
        activation_deadline_at: null,
        data_allowance_bytes: null,
        data_used_bytes: 0,
        suspended_at: null,
        expired_at: null,
        revoked_at: null,
        status_reason: null,
        created_at: "2026-11-01T12:00:00Z",
      },
      {
        id: "sub-far-2222",
        tenant_id: "t-1",
        customer_id: "c-2",
        network_account_id: "na-2",
        package_snapshot_id: "ps-1",
        status: "ACTIVE",
        validity_start_policy: "PAYMENT_CONFIRMATION",
        scheduled_start_at: null,
        starts_at: "2026-11-01T12:00:00Z",
        expires_at: "2027-01-15T12:00:00Z", // >14 days
        activation_deadline_at: null,
        data_allowance_bytes: null,
        data_used_bytes: 0,
        suspended_at: null,
        expired_at: null,
        revoked_at: null,
        status_reason: null,
        created_at: "2026-11-01T12:00:00Z",
      },
    ];

    const { rerender } = render(
      <ExpiringSoonWidget subscriptions={[]} loading error={null} nowMs={nowMs} />
    );
    expect(
      screen.getByLabelText("Loading expiring subscriptions")
    ).toHaveAttribute("aria-busy", "true");

    rerender(
      <ExpiringSoonWidget
        subscriptions={[]}
        loading={false}
        error="Subscriptions API failed"
        onRetry={onRetry}
        nowMs={nowMs}
      />
    );
    await user.click(screen.getByRole("button", { name: /retry/i }));
    expect(onRetry).toHaveBeenCalledTimes(1);

    rerender(
      <ExpiringSoonWidget
        subscriptions={subs}
        loading={false}
        error={null}
        nowMs={nowMs}
      />
    );
    expect(screen.getByText(/sub-soon/i)).toBeInTheDocument();
    expect(screen.queryByText(/sub-far/i)).not.toBeInTheDocument();
    expect(screen.getByText("2d left")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Renew" })).toHaveAttribute(
      "href",
      "/dashboard/payments"
    );
  });

  it("renders RecentPaymentsWidget with M-Pesa/Pesapal transactions and empty state", () => {
    const payments: PaymentRecord[] = [
      {
        id: "pay-1",
        tenant_id: "t-1",
        payment_intent_id: "int-1",
        gateway_account_id: "gw-1",
        customer_id: "c-1",
        provider_code: "PESAPAL_V3",
        provider_transaction_ref: "PSP-LIVE-100",
        callback_receipt_number: null,
        receipt_verification_status: "VERIFIED",
        amount: "2500.00",
        currency_code: "KES",
        payer_phone_e164: "+254700000001",
        settlement_status: "SETTLED",
        received_at: "2026-12-01T10:00:00Z",
        created_at: "2026-12-01T10:00:00Z",
      },
    ];

    const { rerender } = render(
      <RecentPaymentsWidget payments={[]} loading={false} error={null} />
    );
    expect(screen.getByText("No recent payments")).toBeInTheDocument();

    rerender(
      <RecentPaymentsWidget payments={payments} loading={false} error={null} />
    );
    expect(screen.getByText("PSP-LIVE-100")).toBeInTheDocument();
    expect(screen.getByText("KES 2500.00")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /View Ledger/i })).toHaveAttribute(
      "href",
      "/dashboard/payments"
    );
  });
});
