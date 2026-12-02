"use client";

import type {
  AllocatedRefundResult,
  GatewayAccount,
  PaymentAllocation,
  PaymentIntent,
  PaymentOutboxEvent,
  PaymentReconciliation,
  PaymentRecord,
  PaymentRefund,
} from "@wiflow/types";
import { AlertTriangle, Copy, CreditCard, Plus, RefreshCw, Send } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  Modal,
  PageHeader,
  PermissionGate,
  SearchFilterBar,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import {
  initiateStkPush,
  listGatewayAccounts,
  listPaymentAllocations,
  listPaymentOutbox,
  listPaymentReconciliations,
  listPayments,
  recordManualReconciliation,
  recordPaymentRefund,
  registerGatewayAccount,
} from "@/lib/api/payments";
import { createAllocatedRefund } from "@/lib/api/subscriptions";
import { PAYMENTS_ROUTE_PERMISSIONS } from "@/lib/navigation";

type PaymentsTab = "ledger" | "reconciliations" | "gateways" | "outbox";

function generateIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `stk-${crypto.randomUUID()}`;
  }
  return `stk-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function PaymentsPage() {
  const { workspace, hasPermission } = useAuth();
  const canRead = hasPermission("payments.read");
  const canManage = hasPermission("payments.manage");
  const canRefund = hasPermission("payments.refund");
  const canReconcile = hasPermission("payments.reconcile");
  const defaultCurrency = workspace?.tenant.currency_code || "KES";

  const [activeTab, setActiveTab] = useState<PaymentsTab>("ledger");
  const [payments, setPayments] = useState<PaymentRecord[]>([]);
  const [reconciliations, setReconciliations] = useState<PaymentReconciliation[]>([]);
  const [gateways, setGateways] = useState<GatewayAccount[]>([]);
  const [outbox, setOutbox] = useState<PaymentOutboxEvent[]>([]);
  const [loading, setLoading] = useState(canRead);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [settlementFilter, setSettlementFilter] = useState("ALL");

  // Payment Detail + Allocations + Refund workflow
  const [selectedPayment, setSelectedPayment] = useState<PaymentRecord | null>(null);
  const [allocations, setAllocations] = useState<PaymentAllocation[]>([]);
  const [allocLoading, setAllocLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [refundType, setRefundType] = useState<
    "FULL_REFUND" | "PARTIAL_REFUND" | "PROVIDER_REVERSAL"
  >("FULL_REFUND");
  const [refundAmount, setRefundAmount] = useState("");
  const [refundReason, setRefundReason] = useState("");
  const [refundProviderRef, setRefundProviderRef] = useState("");
  const [selectedAllocId, setSelectedAllocId] = useState("");
  const [refundConfirmOpen, setRefundConfirmOpen] = useState(false);
  const [refundSubmitting, setRefundSubmitting] = useState(false);
  const [refundAmbiguousWarning, setRefundAmbiguousWarning] = useState(false);
  const [refundOutcome, setRefundOutcome] = useState<
    | { kind: "allocated"; data: AllocatedRefundResult }
    | { kind: "ledger"; data: PaymentRefund }
    | null
  >(null);

  // STK Push modal (stable Idempotency-Key preserved across ambiguous retries!)
  const [stkOpen, setStkOpen] = useState(false);
  const [stkGatewayId, setStkGatewayId] = useState("");
  const [stkPhone, setStkPhone] = useState("");
  const [stkAmount, setStkAmount] = useState("");
  const [stkCurrency, setStkCurrency] = useState(defaultCurrency);
  const [stkDescription, setStkDescription] = useState("WiFiFlow Package");
  const [stkIdempotencyKey, setStkIdempotencyKey] = useState("");
  const [stkConfirmOpen, setStkConfirmOpen] = useState(false);
  const [stkSubmitting, setStkSubmitting] = useState(false);
  const [stkError, setStkError] = useState<string | null>(null);
  const [stkAmbiguous, setStkAmbiguous] = useState(false);
  const [stkResult, setStkResult] = useState<PaymentIntent | null>(null);

  // Gateway Registration modal (ephemeral one-time callback_url)
  const [gwOpen, setGwOpen] = useState(false);
  const [gwEnv, setGwEnv] = useState<"SANDBOX" | "PRODUCTION">("SANDBOX");
  const [gwShortcode, setGwShortcode] = useState("");
  const [gwType, setGwType] = useState<"PAYBILL" | "TILL">("PAYBILL");
  const [gwCallbackBase, setGwCallbackBase] = useState("");
  const [gwKey, setGwKey] = useState("");
  const [gwSecret, setGwSecret] = useState("");
  const [gwPasskey, setGwPasskey] = useState("");
  const [gwError, setGwError] = useState<string | null>(null);
  const [gwSubmitting, setGwSubmitting] = useState(false);
  const [oneTimeCallbackUrl, setOneTimeCallbackUrl] = useState<string | null>(null);

  // Manual Reconciliation modal
  const [reconOpen, setReconOpen] = useState(false);
  const [reconStatus, setReconStatus] = useState<"OPEN" | "RESOLVED" | "DISPUTED">("RESOLVED");
  const [reconCurrency, setReconCurrency] = useState(defaultCurrency);
  const [reconReason, setReconReason] = useState("");
  const [reconError, setReconError] = useState<string | null>(null);
  const [reconSubmitting, setReconSubmitting] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    const [payRes, reconRes, gwRes, outboxRes] = await Promise.all([
      listPayments(),
      listPaymentReconciliations(),
      listGatewayAccounts(),
      listPaymentOutbox(),
    ]);
    setLoading(false);

    const errs: string[] = [];
    if (payRes.ok && payRes.data) setPayments(payRes.data);
    else errs.push(payRes.error || "Unable to load payments.");

    if (reconRes.ok && reconRes.data) setReconciliations(reconRes.data);
    else errs.push(reconRes.error || "Unable to load reconciliations.");

    if (gwRes.ok && gwRes.data) setGateways(gwRes.data);
    else errs.push(gwRes.error || "Unable to load gateways.");

    if (outboxRes.ok && outboxRes.data) setOutbox(outboxRes.data);
    else errs.push(outboxRes.error || "Unable to load payment outbox.");

    if (errs.length > 0) setError(errs.join(" · "));
  }, []);

  useEffect(() => {
    if (!canRead) return;
    let active = true;
    async function init() {
      const [payRes, reconRes, gwRes, outboxRes] = await Promise.all([
        listPayments(),
        listPaymentReconciliations(),
        listGatewayAccounts(),
        listPaymentOutbox(),
      ]);
      if (!active) return;
      setLoading(false);
      if (payRes.ok && payRes.data) setPayments(payRes.data);
      if (reconRes.ok && reconRes.data) setReconciliations(reconRes.data);
      if (gwRes.ok && gwRes.data) setGateways(gwRes.data);
      if (outboxRes.ok && outboxRes.data) setOutbox(outboxRes.data);
      const firstErr =
        (!payRes.ok && payRes.error) ||
        (!reconRes.ok && reconRes.error) ||
        (!gwRes.ok && gwRes.error) ||
        (!outboxRes.ok && outboxRes.error) ||
        null;
      if (firstErr) setError(firstErr);
    }
    void init();
    return () => {
      active = false;
    };
  }, [canRead]);

  const filteredPayments = useMemo(() => {
    const q = search.trim().toLowerCase();
    return payments.filter((p) => {
      if (settlementFilter !== "ALL" && p.settlement_status !== settlementFilter) return false;
      if (!q) return true;
      return (
        p.provider_transaction_ref.toLowerCase().includes(q) ||
        (p.callback_receipt_number || "").toLowerCase().includes(q) ||
        (p.payer_phone_e164 || "").toLowerCase().includes(q) ||
        p.id.toLowerCase().includes(q)
      );
    });
  }, [payments, search, settlementFilter]);

  async function inspectPayment(payment: PaymentRecord) {
    setSelectedPayment(payment);
    setAllocLoading(true);
    setDetailError(null);
    setRefundOutcome(null);
    setRefundAmbiguousWarning(false);
    setRefundReason("");
    setRefundProviderRef("");
    setRefundAmount(payment.amount);
    setAllocations([]);
    setSelectedAllocId("");

    const res = await listPaymentAllocations(payment.id);
    setAllocLoading(false);
    if (!res.ok || !res.data) {
      setDetailError(res.error || "Unable to load payment allocations.");
      return;
    }
    setAllocations(res.data);
    if (res.data[0]) {
      setSelectedAllocId(res.data[0].id);
      setRefundAmount(res.data[0].amount);
    }
  }

  function handleRefundFormSubmit(event: React.FormEvent) {
    event.preventDefault();
    setDetailError(null);
    const num = Number(refundAmount);
    if (!Number.isFinite(num) || num <= 0) {
      setDetailError("Refund amount must be a positive number.");
      return;
    }
    if (refundReason.trim().length < 3) {
      setDetailError("Refund reason must be at least 3 characters.");
      return;
    }
    if (allocations.length > 0 && !selectedAllocId) {
      setDetailError("Select a payment allocation to refund.");
      return;
    }
    setRefundConfirmOpen(true);
  }

  async function executeRefund() {
    if (!selectedPayment) return;
    setRefundSubmitting(true);
    setRefundConfirmOpen(false);
    setDetailError(null);

    const amountStr = Number(refundAmount).toFixed(2);
    if (allocations.length > 0 && selectedAllocId) {
      const res = await createAllocatedRefund(selectedPayment.id, {
        refund_type: refundType,
        reason: refundReason.trim(),
        provider_reference: refundProviderRef.trim() || null,
        allocations: [{ payment_allocation_id: selectedAllocId, amount: amountStr }],
      });
      setRefundSubmitting(false);
      if (!res.ok || !res.data) {
        if (res.status === 0 || res.status >= 500) {
          setRefundAmbiguousWarning(true);
        }
        setDetailError(res.error || "Refund request failed.");
        return;
      }
      setRefundOutcome({ kind: "allocated", data: res.data });
      await loadAll();
    } else {
      const res = await recordPaymentRefund(selectedPayment.id, {
        refund_type: refundType,
        amount: amountStr,
        reason: refundReason.trim(),
        provider_reference: refundProviderRef.trim() || null,
      });
      setRefundSubmitting(false);
      if (!res.ok || !res.data) {
        if (res.status === 0 || res.status >= 500) {
          setRefundAmbiguousWarning(true);
        }
        setDetailError(res.error || "Refund request failed.");
        return;
      }
      setRefundOutcome({ kind: "ledger", data: res.data });
      await loadAll();
    }
  }

  function openNewStkPushModal() {
    setStkError(null);
    setStkAmbiguous(false);
    setStkResult(null);
    setStkCurrency(defaultCurrency);
    if (!stkGatewayId && gateways[0]) setStkGatewayId(gateways[0].id);
    // Generate a fresh Idempotency-Key ONLY for a genuinely new payment attempt.
    setStkIdempotencyKey(generateIdempotencyKey());
    setStkOpen(true);
  }

  function handleStkFormSubmit(event: React.FormEvent) {
    event.preventDefault();
    setStkError(null);
    const amt = Number(stkAmount);
    if (!stkGatewayId) {
      setStkError("Select an M-Pesa gateway account.");
      return;
    }
    if (!Number.isFinite(amt) || amt <= 0) {
      setStkError("Expected amount must be greater than zero.");
      return;
    }
    if (stkPhone.trim().length < 9) {
      setStkError("Enter a valid payer phone number in E.164 format (e.g. +254712345678).");
      return;
    }
    setStkConfirmOpen(true);
  }

  async function executeStkPush() {
    setStkSubmitting(true);
    setStkConfirmOpen(false);
    setStkError(null);

    const res = await initiateStkPush(
      {
        gateway_account_id: stkGatewayId,
        expected_amount: Number(stkAmount).toFixed(2),
        currency_code: stkCurrency.trim().toUpperCase(),
        payer_phone_e164: stkPhone.trim(),
        description: stkDescription.trim() || "WiFiFlow Package",
      },
      stkIdempotencyKey
    );
    setStkSubmitting(false);

    if (!res.ok || !res.data) {
      // Preserve stkIdempotencyKey on ambiguous/network/5xx failures so retrying is idempotent!
      if (res.status === 0 || res.status >= 500) {
        setStkAmbiguous(true);
      }
      setStkError(res.error || "Unable to initiate STK Push.");
      return;
    }

    setStkAmbiguous(false);
    setStkResult(res.data);
  }

  async function handleRegisterGateway(event: React.FormEvent) {
    event.preventDefault();
    setGwError(null);
    setGwSubmitting(true);
    const res = await registerGatewayAccount({
      provider_code: "MPESA_DARAJA",
      environment: gwEnv,
      shortcode: gwShortcode.trim(),
      shortcode_type: gwType,
      callback_base_url: gwCallbackBase.trim(),
      consumer_key: gwKey.trim(),
      consumer_secret: gwSecret.trim(),
      passkey: gwPasskey.trim(),
    });
    setGwSubmitting(false);
    if (!res.ok || !res.data) {
      setGwError(res.error || "Unable to register M-Pesa gateway.");
      return;
    }
    setGwOpen(false);
    setGwKey("");
    setGwSecret("");
    setGwPasskey("");
    // Ephemeral one-time callback URL (contains callback secret; never stored in browser storage).
    setOneTimeCallbackUrl(res.data.callback_url);
    await loadAll();
  }

  async function handleManualReconciliation(event: React.FormEvent) {
    event.preventDefault();
    setReconError(null);
    if (reconReason.trim().length < 3) {
      setReconError("Reason must be at least 3 characters.");
      return;
    }
    setReconSubmitting(true);
    const res = await recordManualReconciliation({
      status: reconStatus,
      currency_code: reconCurrency.trim().toUpperCase(),
      reason: reconReason.trim(),
    });
    setReconSubmitting(false);
    if (!res.ok || !res.data) {
      setReconError(res.error || "Unable to record manual reconciliation.");
      return;
    }
    setReconOpen(false);
    setReconReason("");
    setNotice(`Manual reconciliation recorded (${res.data.status}).`);
    await loadAll();
  }

  const paymentColumns: DataTableColumn<PaymentRecord>[] = [
    {
      key: "ref",
      header: "Transaction Reference",
      render: (p) => (
        <div>
          <p className="font-mono text-xs font-medium text-slate-900">
            {p.provider_transaction_ref}
          </p>
          <p className="text-[11px] text-slate-500">
            {p.payer_phone_e164 || "—"} · {p.provider_code}
          </p>
        </div>
      ),
    },
    {
      key: "amount",
      header: "Amount",
      align: "right",
      render: (p) => (
        <span className="font-semibold text-slate-900">
          {p.currency_code} {p.amount}
        </span>
      ),
    },
    {
      key: "settlement",
      header: "Settlement",
      render: (p) => (
        <StatusBadge
          label={p.settlement_status}
          tone={toneForStatus(p.settlement_status)}
          dot
        />
      ),
    },
    {
      key: "verification",
      header: "Receipt Verification",
      render: (p) => (
        <StatusBadge label={p.receipt_verification_status} tone="neutral" />
      ),
    },
    {
      key: "received",
      header: "Received",
      render: (p) => (
        <span className="text-xs text-slate-500">
          {new Date(p.received_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Details",
      align: "right",
      render: (p) => (
        <button
          type="button"
          onClick={() => void inspectPayment(p)}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Inspect
        </button>
      ),
    },
  ];

  const reconColumns: DataTableColumn<PaymentReconciliation>[] = [
    {
      key: "type",
      header: "Reconciliation",
      render: (r) => (
        <div>
          <p className="font-medium text-slate-900">{r.reconciliation_type}</p>
          <p className="max-w-xs truncate text-xs text-slate-500">{r.reason}</p>
        </div>
      ),
    },
    {
      key: "status",
      header: "Reconciliation Status",
      render: (r) => <StatusBadge label={r.status} tone={toneForStatus(r.status)} dot />,
    },
    {
      key: "discrepancy",
      header: "Discrepancy",
      align: "right",
      render: (r) => (
        <span className="font-mono text-xs">
          {r.discrepancy_amount !== null ? `${r.currency_code} ${r.discrepancy_amount}` : "—"}
        </span>
      ),
    },
    {
      key: "created",
      header: "Recorded",
      render: (r) => (
        <span className="text-xs text-slate-500">{new Date(r.created_at).toLocaleString()}</span>
      ),
    },
  ];

  const gatewayColumns: DataTableColumn<GatewayAccount>[] = [
    {
      key: "shortcode",
      header: "Shortcode",
      render: (g) => (
        <div>
          <p className="font-mono font-medium text-slate-900">{g.shortcode}</p>
          <p className="text-xs text-slate-500">
            {g.provider_code} · {g.shortcode_type}
          </p>
        </div>
      ),
    },
    {
      key: "env",
      header: "Environment",
      render: (g) => (
        <StatusBadge
          label={g.environment}
          tone={g.environment === "PRODUCTION" ? "info" : "warning"}
        />
      ),
    },
    {
      key: "active",
      header: "Status",
      render: (g) => (
        <StatusBadge
          label={g.is_active ? "ACTIVE" : "INACTIVE"}
          tone={g.is_active ? "success" : "neutral"}
          dot
        />
      ),
    },
    {
      key: "keyVersion",
      header: "Key Version",
      align: "center",
      render: (g) => <span className="font-mono text-xs">v{g.key_version}</span>,
    },
  ];

  const outboxColumns: DataTableColumn<PaymentOutboxEvent>[] = [
    {
      key: "event",
      header: "Event Type",
      render: (o) => <span className="font-mono text-xs font-medium">{o.event_type}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (o) => <StatusBadge label={o.status} tone={toneForStatus(o.status)} dot />,
    },
    {
      key: "attempts",
      header: "Attempts",
      align: "center",
      render: (o) => <span className="font-mono text-xs">{o.attempts}</span>,
    },
    {
      key: "created",
      header: "Created",
      render: (o) => (
        <span className="text-xs text-slate-500">{new Date(o.created_at).toLocaleString()}</span>
      ),
    },
  ];

  return (
    <PermissionGate
      anyOf={[...PAYMENTS_ROUTE_PERMISSIONS]}
      showForbidden
    >
      <div className="space-y-6">
        <PageHeader
          eyebrow="Financial Ledger"
          title="Payments, M-Pesa & Reconciliations"
          description="Immutable payment ledger, allocation inspection, idempotent STK Push, refunds, and manual reconciliations."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void loadAll()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Refresh
              </button>
              {canManage && (
                <button
                  type="button"
                  onClick={openNewStkPushModal}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Send className="h-3.5 w-3.5" aria-hidden="true" />
                  Initiate STK Push
                </button>
              )}
              {canReconcile && activeTab === "reconciliations" && (
                <button
                  type="button"
                  onClick={() => {
                    setReconError(null);
                    setReconCurrency(defaultCurrency);
                    setReconOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  Manual Reconciliation
                </button>
              )}
              {canManage && activeTab === "gateways" && (
                <button
                  type="button"
                  onClick={() => {
                    setGwError(null);
                    setGwOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <CreditCard className="h-3.5 w-3.5" aria-hidden="true" />
                  Register Gateway
                </button>
              )}
            </div>
          }
        />

        {error && <ErrorBanner message={error} onRetry={() => void loadAll()} />}
        {notice && (
          <div
            role="status"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
          >
            {notice}
          </div>
        )}

        <div role="tablist" aria-label="Payment sections" className="flex flex-wrap gap-2 border-b border-slate-200">
          {(
            [
              ["ledger", `Payment Ledger (${payments.length})`],
              ["reconciliations", `Reconciliations (${reconciliations.length})`],
              ["gateways", `M-Pesa Gateways (${gateways.length})`],
              ["outbox", `Outbox (${outbox.length})`],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={activeTab === key}
              onClick={() => setActiveTab(key)}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === key
                  ? "border-sky-600 text-sky-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {activeTab === "ledger" && (
          <div className="space-y-4">
            <SearchFilterBar
              searchValue={search}
              onSearchChange={setSearch}
              searchPlaceholder="Search by M-Pesa ref, receipt, phone, or payment ID..."
              filters={[
                {
                  id: "settlement",
                  label: "Filter by settlement status",
                  value: settlementFilter,
                  onChange: setSettlementFilter,
                  options: [
                    { label: "All settlement statuses", value: "ALL" },
                    { label: "Settled", value: "SETTLED" },
                    { label: "Partially Refunded", value: "PARTIALLY_REFUNDED" },
                    { label: "Refunded", value: "REFUNDED" },
                    { label: "Reversed", value: "REVERSED" },
                  ],
                },
              ]}
              hasActiveFilters={Boolean(search || settlementFilter !== "ALL")}
              onReset={() => {
                setSearch("");
                setSettlementFilter("ALL");
              }}
            />

            <DataTable
              columns={paymentColumns}
              rows={filteredPayments}
              rowKey={(p) => p.id}
              loading={loading}
              emptyTitle="No payments recorded"
              emptyDescription="Settled M-Pesa payments appear here as immutable ledger entries."
              caption="Immutable payment ledger"
            />
          </div>
        )}

        {activeTab === "reconciliations" && (
          <DataTable
            columns={reconColumns}
            rows={reconciliations}
            rowKey={(r) => r.id}
            loading={loading}
            emptyTitle="No payment reconciliations"
            emptyDescription="Manual and automated Daraja status reconciliations appear here."
            caption="Payment reconciliations"
          />
        )}

        {activeTab === "gateways" && (
          <DataTable
            columns={gatewayColumns}
            rows={gateways}
            rowKey={(g) => g.id}
            loading={loading}
            emptyTitle="No M-Pesa gateways configured"
            emptyDescription="Register a Daraja Paybill or Till gateway account to enable STK Push."
            caption="M-Pesa gateway accounts"
          />
        )}

        {activeTab === "outbox" && (
          <DataTable
            columns={outboxColumns}
            rows={outbox}
            rowKey={(o) => o.id}
            loading={loading}
            emptyTitle="Payment outbox is empty"
            emptyDescription="Transactional outbox events linking settled payments to subscription provisioning appear here."
            caption="Payment outbox events"
          />
        )}

        {/* Payment Detail, Allocations & Refund Modal */}
        <Modal
          open={selectedPayment !== null && !refundConfirmOpen}
          title={`Payment ${selectedPayment?.provider_transaction_ref || ""}`}
          description={
            selectedPayment
              ? `${selectedPayment.currency_code} ${selectedPayment.amount} · Settlement: ${selectedPayment.settlement_status}`
              : undefined
          }
          onClose={() => setSelectedPayment(null)}
          maxWidthClass="max-w-2xl"
        >
          {detailError && <ErrorBanner message={detailError} className="mb-4" />}

          {refundAmbiguousWarning && (
            <div
              role="alert"
              className="mb-4 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-900"
            >
              <div className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
                <div>
                  <p className="font-semibold">Ambiguous refund outcome — do not blindly resubmit</p>
                  <p className="mt-1">
                    The refund endpoint does not currently support idempotency keys. Verify whether
                    the refund was recorded on the backend before attempting another submission.
                  </p>
                  <button
                    type="button"
                    onClick={() => setRefundAmbiguousWarning(false)}
                    className="mt-2 rounded-lg border border-amber-400 bg-white px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100"
                  >
                    I have verified status and want to unlock form
                  </button>
                </div>
              </div>
            </div>
          )}

          {refundOutcome && (
            <div
              role="status"
              className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900"
            >
              <p className="font-semibold">
                Refund recorded (Status: {refundOutcome.data.status})
              </p>
              <p className="mt-1 font-mono">
                Ref ID:{" "}
                {refundOutcome.kind === "allocated"
                  ? refundOutcome.data.refund_id
                  : refundOutcome.data.id}{" "}
                · {refundOutcome.data.currency_code}{" "}
                {refundOutcome.kind === "allocated"
                  ? refundOutcome.data.total_amount
                  : refundOutcome.data.amount}
              </p>
              {refundOutcome.kind === "allocated" &&
                refundOutcome.data.affected_subscription_ids.length > 0 && (
                  <p className="mt-1">
                    Affected subscriptions: {refundOutcome.data.affected_subscription_ids.join(", ")}
                  </p>
                )}
            </div>
          )}

          {/* Immutable Allocations */}
          <section className="space-y-2">
            <h3 className="text-sm font-semibold text-slate-900">
              Payment Allocations ({allocations.length})
            </h3>
            {allocLoading ? (
              <p className="text-xs text-slate-500">Loading allocations...</p>
            ) : allocations.length === 0 ? (
              <p className="text-xs text-slate-500">
                No subscription allocations recorded for this payment.
              </p>
            ) : (
              <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                {allocations.map((a) => (
                  <div
                    key={a.id}
                    className="flex items-center justify-between px-3 py-2 text-xs"
                  >
                    <div>
                      <p className="font-medium text-slate-900">{a.allocation_type}</p>
                      <p className="font-mono text-slate-500">
                        {a.target_resource_type || "ledger"}: {a.target_resource_id || a.id.slice(0, 8)}
                      </p>
                    </div>
                    <span className="font-semibold text-slate-900">
                      {a.currency_code} {a.amount}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Refund Form (strictly gated by payments.refund) */}
          {canRefund && selectedPayment && (
            <form
              onSubmit={handleRefundFormSubmit}
              className="mt-6 space-y-3 border-t border-slate-100 pt-5"
            >
              <h3 className="text-sm font-semibold text-slate-900">
                Record {allocations.length > 0 ? "Allocation-Aware Refund" : "Ledger Refund"}
              </h3>

              {allocations.length > 0 && (
                <div>
                  <label htmlFor="refund-alloc" className="block text-xs font-medium text-slate-700">
                    Target allocation
                  </label>
                  <select
                    id="refund-alloc"
                    value={selectedAllocId}
                    disabled={refundSubmitting || refundAmbiguousWarning}
                    onChange={(e) => setSelectedAllocId(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                  >
                    {allocations.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.allocation_type} — {a.currency_code} {a.amount} ({a.id.slice(0, 8)})
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="refund-type" className="block text-xs font-medium text-slate-700">
                    Refund type
                  </label>
                  <select
                    id="refund-type"
                    value={refundType}
                    disabled={refundSubmitting || refundAmbiguousWarning}
                    onChange={(e) =>
                      setRefundType(
                        e.target.value as "FULL_REFUND" | "PARTIAL_REFUND" | "PROVIDER_REVERSAL"
                      )
                    }
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                  >
                    <option value="FULL_REFUND">Full Refund</option>
                    <option value="PARTIAL_REFUND">Partial Refund</option>
                    <option value="PROVIDER_REVERSAL">Provider Reversal</option>
                  </select>
                </div>

                <div>
                  <label htmlFor="refund-amount" className="block text-xs font-medium text-slate-700">
                    Amount ({selectedPayment.currency_code})
                  </label>
                  <input
                    id="refund-amount"
                    type="number"
                    step="0.01"
                    min="0.01"
                    required
                    disabled={refundSubmitting || refundAmbiguousWarning}
                    value={refundAmount}
                    onChange={(e) => setRefundAmount(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                  />
                </div>
              </div>

              <div>
                <label htmlFor="refund-reason" className="block text-xs font-medium text-slate-700">
                  Reason (required)
                </label>
                <input
                  id="refund-reason"
                  type="text"
                  required
                  minLength={3}
                  disabled={refundSubmitting || refundAmbiguousWarning}
                  value={refundReason}
                  onChange={(e) => setRefundReason(e.target.value)}
                  placeholder="Duplicate customer payment"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                />
              </div>

              <div>
                <label htmlFor="refund-ref" className="block text-xs font-medium text-slate-700">
                  Provider reference (optional)
                </label>
                <input
                  id="refund-ref"
                  type="text"
                  disabled={refundSubmitting || refundAmbiguousWarning}
                  value={refundProviderRef}
                  onChange={(e) => setRefundProviderRef(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 font-mono text-xs"
                />
              </div>

              <div className="flex justify-end pt-1">
                <button
                  type="submit"
                  disabled={refundSubmitting || refundAmbiguousWarning}
                  className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-medium text-white hover:bg-rose-700 disabled:opacity-50"
                >
                  {refundSubmitting ? "Recording refund..." : "Continue to refund confirmation"}
                </button>
              </div>
            </form>
          )}
        </Modal>

        <ConfirmDialog
          open={refundConfirmOpen}
          title="Confirm financial refund?"
          description={`Record ${refundType} of ${selectedPayment?.currency_code || ""} ${refundAmount} for payment ${selectedPayment?.provider_transaction_ref || ""}. ${
            allocations.length > 0
              ? "Linked subscriptions may be revoked and disconnected."
              : "This writes an immutable refund entry."
          }`}
          confirmLabel="Record refund"
          variant="danger"
          loading={refundSubmitting}
          onConfirm={() => void executeRefund()}
          onCancel={() => setRefundConfirmOpen(false)}
        />

        {/* STK Push Modal (preserves Idempotency-Key across ambiguous retries) */}
        <Modal
          open={stkOpen && !stkConfirmOpen}
          title="Initiate M-Pesa STK Push"
          description="Sends an idempotent Daraja STK Push prompt using a stable Idempotency-Key."
          onClose={() => setStkOpen(false)}
          disabled={stkSubmitting}
        >
          {stkError && <ErrorBanner message={stkError} className="mb-4" />}

          {stkAmbiguous && (
            <div
              role="alert"
              className="mb-4 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900"
            >
              <p className="font-semibold">Ambiguous network/server outcome</p>
              <p className="mt-1">
                Retrying will reuse the exact same Idempotency-Key (
                <span className="font-mono">{stkIdempotencyKey}</span>) to prevent duplicate charges.
              </p>
            </div>
          )}

          {stkResult ? (
            <div className="space-y-4">
              <div
                role="status"
                className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-900"
              >
                <p className="font-semibold">STK Push submitted ({stkResult.status})</p>
                <p className="mt-1 font-mono">
                  Ref: {stkResult.internal_reference} · {stkResult.currency_code}{" "}
                  {stkResult.expected_amount}
                </p>
                <p className="mt-1 font-mono text-[11px]">
                  Idempotency-Key: {stkResult.idempotency_key}
                </p>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={openNewStkPushModal}
                  className="rounded-lg border border-slate-300 px-3 py-2 text-xs font-medium text-slate-700"
                >
                  New payment attempt
                </button>
                <button
                  type="button"
                  onClick={() => setStkOpen(false)}
                  className="rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white"
                >
                  Done
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleStkFormSubmit} className="space-y-4">
              <div>
                <label htmlFor="stk-gw" className="block text-sm font-medium text-slate-700">
                  M-Pesa gateway
                </label>
                <select
                  id="stk-gw"
                  required
                  value={stkGatewayId}
                  onChange={(e) => setStkGatewayId(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="">Select gateway...</option>
                  {gateways
                    .filter((g) => g.is_active)
                    .map((g) => (
                      <option key={g.id} value={g.id}>
                        {g.shortcode} ({g.environment})
                      </option>
                    ))}
                </select>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label htmlFor="stk-phone" className="block text-sm font-medium text-slate-700">
                    Payer phone (E.164)
                  </label>
                  <input
                    id="stk-phone"
                    type="text"
                    required
                    placeholder="+254712345678"
                    value={stkPhone}
                    onChange={(e) => setStkPhone(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="stk-amount" className="block text-sm font-medium text-slate-700">
                    Amount
                  </label>
                  <input
                    id="stk-amount"
                    type="number"
                    step="0.01"
                    min="0.01"
                    required
                    value={stkAmount}
                    onChange={(e) => setStkAmount(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="stk-currency"
                    className="block text-sm font-medium text-slate-700"
                  >
                    Currency (ISO 3-letter)
                  </label>
                  <input
                    id="stk-currency"
                    type="text"
                    minLength={3}
                    maxLength={3}
                    required
                    value={stkCurrency}
                    onChange={(e) => setStkCurrency(e.target.value.toUpperCase())}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                  />
                </div>
                <div>
                  <label htmlFor="stk-desc" className="block text-sm font-medium text-slate-700">
                    Description
                  </label>
                  <input
                    id="stk-desc"
                    type="text"
                    required
                    value={stkDescription}
                    onChange={(e) => setStkDescription(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              </div>

              <p className="font-mono text-[11px] text-slate-500">
                Idempotency-Key: {stkIdempotencyKey}
              </p>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setStkOpen(false)}
                  className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={stkSubmitting}
                  className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                >
                  {stkAmbiguous ? "Retry with same key" : "Continue to confirmation"}
                </button>
              </div>
            </form>
          )}
        </Modal>

        <ConfirmDialog
          open={stkConfirmOpen}
          title="Send M-Pesa STK Push?"
          description={`Prompt ${stkPhone} for ${stkCurrency} ${stkAmount} using Idempotency-Key ${stkIdempotencyKey}.`}
          confirmLabel="Send STK Push"
          variant="primary"
          loading={stkSubmitting}
          onConfirm={() => void executeStkPush()}
          onCancel={() => setStkConfirmOpen(false)}
        />

        {/* Register Gateway Modal */}
        <Modal
          open={gwOpen}
          title="Register M-Pesa Daraja Gateway"
          onClose={() => setGwOpen(false)}
          disabled={gwSubmitting}
        >
          {gwError && <ErrorBanner message={gwError} className="mb-4" />}
          <form onSubmit={handleRegisterGateway} className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="gw-env" className="block text-xs font-medium text-slate-700">
                  Environment
                </label>
                <select
                  id="gw-env"
                  value={gwEnv}
                  onChange={(e) => setGwEnv(e.target.value as "SANDBOX" | "PRODUCTION")}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="SANDBOX">Sandbox</option>
                  <option value="PRODUCTION">Production</option>
                </select>
              </div>
              <div>
                <label htmlFor="gw-type" className="block text-xs font-medium text-slate-700">
                  Shortcode type
                </label>
                <select
                  id="gw-type"
                  value={gwType}
                  onChange={(e) => setGwType(e.target.value as "PAYBILL" | "TILL")}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="PAYBILL">Paybill</option>
                  <option value="TILL">Till</option>
                </select>
              </div>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="gw-shortcode" className="block text-xs font-medium text-slate-700">
                  Shortcode
                </label>
                <input
                  id="gw-shortcode"
                  type="text"
                  required
                  value={gwShortcode}
                  onChange={(e) => setGwShortcode(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="gw-cb" className="block text-xs font-medium text-slate-700">
                  Callback base URL
                </label>
                <input
                  id="gw-cb"
                  type="url"
                  required
                  placeholder="https://api.example.com"
                  value={gwCallbackBase}
                  onChange={(e) => setGwCallbackBase(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </div>
            <div>
              <label htmlFor="gw-key" className="block text-xs font-medium text-slate-700">
                Consumer Key
              </label>
              <input
                id="gw-key"
                type="password"
                required
                value={gwKey}
                onChange={(e) => setGwKey(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="gw-secret" className="block text-xs font-medium text-slate-700">
                Consumer Secret
              </label>
              <input
                id="gw-secret"
                type="password"
                required
                value={gwSecret}
                onChange={(e) => setGwSecret(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="gw-passkey" className="block text-xs font-medium text-slate-700">
                Daraja Passkey
              </label>
              <input
                id="gw-passkey"
                type="password"
                required
                value={gwPasskey}
                onChange={(e) => setGwPasskey(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setGwOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={gwSubmitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {gwSubmitting ? "Registering..." : "Register gateway"}
              </button>
            </div>
          </form>
        </Modal>

        {/* One-Time Gateway Callback URL Modal (ephemeral) */}
        <Modal
          open={oneTimeCallbackUrl !== null}
          title="One-Time Daraja Callback URL"
          description="Copy this callback URL now. Its embedded secret is hashed on the server and cleared when you close this modal."
          onClose={() => setOneTimeCallbackUrl(null)}
        >
          {oneTimeCallbackUrl && (
            <div className="space-y-4">
              <div className="break-all rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800">
                {oneTimeCallbackUrl}
              </div>
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => void navigator.clipboard?.writeText(oneTimeCallbackUrl)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  Copy URL
                </button>
              </div>
            </div>
          )}
        </Modal>

        {/* Manual Reconciliation Modal */}
        <Modal
          open={reconOpen}
          title="Record Manual Payment Reconciliation"
          onClose={() => setReconOpen(false)}
          disabled={reconSubmitting}
        >
          {reconError && <ErrorBanner message={reconError} className="mb-4" />}
          <form onSubmit={handleManualReconciliation} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="recon-status" className="block text-sm font-medium text-slate-700">
                  Status
                </label>
                <select
                  id="recon-status"
                  value={reconStatus}
                  onChange={(e) =>
                    setReconStatus(e.target.value as "OPEN" | "RESOLVED" | "DISPUTED")
                  }
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="RESOLVED">Resolved</option>
                  <option value="OPEN">Open</option>
                  <option value="DISPUTED">Disputed</option>
                </select>
              </div>
              <div>
                <label
                  htmlFor="recon-currency"
                  className="block text-sm font-medium text-slate-700"
                >
                  Currency
                </label>
                <input
                  id="recon-currency"
                  type="text"
                  minLength={3}
                  maxLength={3}
                  required
                  value={reconCurrency}
                  onChange={(e) => setReconCurrency(e.target.value.toUpperCase())}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
            </div>
            <div>
              <label htmlFor="recon-reason" className="block text-sm font-medium text-slate-700">
                Audit reason (required)
              </label>
              <textarea
                id="recon-reason"
                rows={3}
                required
                minLength={3}
                value={reconReason}
                onChange={(e) => setReconReason(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setReconOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={reconSubmitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {reconSubmitting ? "Recording..." : "Record reconciliation"}
              </button>
            </div>
          </form>
        </Modal>
      </div>
    </PermissionGate>
  );
}
