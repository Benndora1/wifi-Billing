"use client";

import type { PaymentRecord, Subscription } from "@wiflow/types";
import { ArrowRight, Clock, CreditCard } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import {
  EmptyState,
  ErrorBanner,
  Skeleton,
  StatusBadge,
  toneForStatus,
} from "@/components/ui";

export interface ExpiringSoonWidgetProps {
  subscriptions: Subscription[];
  loading: boolean;
  error: string | null;
  onRetry?: () => void;
  nowMs?: number;
}

const FOURTEEN_DAYS_MS = 14 * 24 * 60 * 60 * 1000;

export function ExpiringSoonWidget({
  subscriptions,
  loading,
  error,
  onRetry,
  nowMs,
}: ExpiringSoonWidgetProps) {
  const [mountNow] = useState(() => Date.now());
  const referenceNow = nowMs ?? mountNow;

  const expiringSoon = subscriptions
    .filter((sub) => {
      if (sub.status !== "ACTIVE" || !sub.expires_at) return false;
      const expMs = new Date(sub.expires_at).getTime();
      if (!Number.isFinite(expMs)) return false;
      const delta = expMs - referenceNow;
      return delta >= 0 && delta <= FOURTEEN_DAYS_MS;
    })
    .sort((a, b) => {
      const aMs = new Date(a.expires_at as string).getTime();
      const bMs = new Date(b.expires_at as string).getTime();
      return aMs - bMs;
    })
    .slice(0, 6);

  return (
    <section
      aria-label="Expiring soon subscriptions"
      className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs"
    >
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-ink-primary">
            Expiring Soon (Next 14 Days)
          </h2>
          <p className="mt-0.5 text-xs text-ink-muted">
            Active subscriptions approaching expiration from authoritative subscription records.
          </p>
        </div>
        <Link
          href="/dashboard/subscriptions"
          className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 hover:underline dark:text-brand-500"
        >
          Manage
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      {error ? (
        <div className="mt-4">
          <ErrorBanner message={error} onRetry={onRetry} />
        </div>
      ) : loading ? (
        <div className="mt-4 space-y-2.5" aria-busy="true" aria-label="Loading expiring subscriptions">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-11 w-full rounded-lg" />
          ))}
        </div>
      ) : expiringSoon.length === 0 ? (
        <EmptyState
          className="mt-4 py-8"
          icon={<Clock className="h-4 w-4" aria-hidden="true" />}
          title="No subscriptions expiring soon"
          description="No active subscriptions are scheduled to expire within the next 14 days."
        />
      ) : (
        <ul className="mt-4 divide-y divide-border-subtle text-xs">
          {expiringSoon.map((sub) => {
            const expMs = new Date(sub.expires_at as string).getTime();
            const daysLeft = Math.max(
              0,
              Math.ceil((expMs - referenceNow) / (24 * 60 * 60 * 1000))
            );
            const badgeTone =
              daysLeft <= 2 ? "danger" : daysLeft <= 5 ? "warning" : "info";
            return (
              <li
                key={sub.id}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5"
              >
                <div className="min-w-0">
                  <p className="font-mono text-xs font-medium text-ink-primary">
                    Sub {sub.id.slice(0, 8)}…
                  </p>
                  <p className="text-[11px] text-ink-muted">
                    Expires {new Date(sub.expires_at as string).toLocaleDateString()}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <StatusBadge
                    label={daysLeft === 0 ? "Expires today" : `${daysLeft}d left`}
                    tone={badgeTone}
                  />
                  <Link
                    href="/dashboard/payments"
                    className="rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1 text-[11px] font-medium text-ink-primary hover:bg-surface-hover"
                  >
                    Renew
                  </Link>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

export interface RecentPaymentsWidgetProps {
  payments: PaymentRecord[];
  loading: boolean;
  error: string | null;
  onRetry?: () => void;
}

export function RecentPaymentsWidget({
  payments,
  loading,
  error,
  onRetry,
}: RecentPaymentsWidgetProps) {
  const recent = [...payments]
    .sort(
      (a, b) =>
        new Date(b.received_at).getTime() - new Date(a.received_at).getTime()
    )
    .slice(0, 6);

  return (
    <section
      aria-label="Recent payments feed"
      className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs"
    >
      <div className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-ink-primary">Recent Payments</h2>
          <p className="mt-0.5 text-xs text-ink-muted">
            Latest settled M-Pesa and Pesapal ledger transactions.
          </p>
        </div>
        <Link
          href="/dashboard/payments"
          className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 hover:underline dark:text-brand-500"
        >
          View Ledger
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      {error ? (
        <div className="mt-4">
          <ErrorBanner message={error} onRetry={onRetry} />
        </div>
      ) : loading ? (
        <div className="mt-4 space-y-2.5" aria-busy="true" aria-label="Loading recent payments">
          {Array.from({ length: 3 }).map((_, i) => (
            <Skeleton key={i} className="h-11 w-full rounded-lg" />
          ))}
        </div>
      ) : recent.length === 0 ? (
        <EmptyState
          className="mt-4 py-8"
          icon={<CreditCard className="h-4 w-4" aria-hidden="true" />}
          title="No recent payments"
          description="Settled M-Pesa and Pesapal transactions will appear here."
        />
      ) : (
        <ul className="mt-4 divide-y divide-border-subtle text-xs">
          {recent.map((pay) => (
            <li
              key={pay.id}
              className="flex flex-wrap items-center justify-between gap-2 py-2.5"
            >
              <div className="min-w-0">
                <p className="font-mono text-xs font-medium text-ink-primary">
                  {pay.provider_transaction_ref}
                </p>
                <p className="text-[11px] text-ink-muted">
                  {pay.provider_code} · {pay.payer_phone_e164 || "—"} ·{" "}
                  {new Date(pay.received_at).toLocaleString()}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <span className="font-semibold text-ink-primary">
                  {pay.currency_code} {pay.amount}
                </span>
                <StatusBadge
                  label={pay.settlement_status}
                  tone={toneForStatus(pay.settlement_status)}
                />
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
