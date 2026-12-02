"use client";

import type {
  PaymentReconciliation,
  ReconciliationUpdateStatus,
} from "@wiflow/types";
import { RefreshCw } from "lucide-react";
import { useState } from "react";

import {
  ErrorBanner,
  Modal,
  StatusBadge,
  toneForStatus,
} from "@/components/ui";
import {
  reconcilePaymentIntent,
  updatePaymentReconciliation,
} from "@/lib/api/payments";

export interface ReconciliationReviewModalProps {
  reconciliation: PaymentReconciliation | null;
  canReconcile: boolean;
  onClose: () => void;
  onUpdated: (updated: PaymentReconciliation) => void;
}

const TRANSITION_OPTIONS: ReconciliationUpdateStatus[] = [
  "INVESTIGATING",
  "RESOLVED",
  "DISMISSED",
  "DISPUTED",
];

export function ReconciliationReviewModal({
  reconciliation,
  canReconcile,
  onClose,
  onUpdated,
}: ReconciliationReviewModalProps) {
  const [nextStatus, setNextStatus] =
    useState<ReconciliationUpdateStatus>("INVESTIGATING");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [queryingIntent, setQueryingIntent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function handleClose() {
    setNotes("");
    setError(null);
    onClose();
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!reconciliation) return;
    setSubmitting(true);
    setError(null);
    const res = await updatePaymentReconciliation(reconciliation.id, {
      status: nextStatus,
      resolution_notes: notes.trim() || null,
    });
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to update reconciliation finding.");
      return;
    }
    setNotes("");
    onUpdated(res.data);
    onClose();
  }

  async function handleQueryIntent() {
    if (!reconciliation?.payment_intent_id) return;
    setQueryingIntent(true);
    setError(null);
    const res = await reconcilePaymentIntent(reconciliation.payment_intent_id);
    setQueryingIntent(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to query provider intent status.");
      return;
    }
    onUpdated(res.data);
    onClose();
  }

  return (
    <Modal
      open={Boolean(reconciliation)}
      title="Reconciliation Finding"
      description={
        reconciliation
          ? `${reconciliation.reconciliation_type} · Created ${new Date(
              reconciliation.created_at
            ).toLocaleString()}`
          : undefined
      }
      onClose={handleClose}
      disabled={submitting || queryingIntent}
    >
      {reconciliation && (
        <div className="space-y-4">
          {error && <ErrorBanner message={error} />}

          <dl className="grid gap-3 rounded-lg border border-border-subtle bg-surface-subtle p-3.5 text-xs sm:grid-cols-2">
            <div>
              <dt className="text-ink-muted">Current Status</dt>
              <dd className="mt-1">
                <StatusBadge
                  label={reconciliation.status}
                  tone={toneForStatus(reconciliation.status)}
                  dot
                />
              </dd>
            </div>
            <div>
              <dt className="text-ink-muted">Discrepancy</dt>
              <dd className="mt-1 font-semibold text-ink-primary">
                {reconciliation.discrepancy_amount
                  ? `${reconciliation.currency_code} ${reconciliation.discrepancy_amount}`
                  : "—"}
              </dd>
            </div>
            <div>
              <dt className="text-ink-muted">Payment ID</dt>
              <dd className="mt-0.5 font-mono text-ink-primary">
                {reconciliation.payment_id || "—"}
              </dd>
            </div>
            <div>
              <dt className="text-ink-muted">Payment Intent ID</dt>
              <dd className="mt-0.5 font-mono text-ink-primary">
                {reconciliation.payment_intent_id || "—"}
              </dd>
            </div>
            <div className="sm:col-span-2">
              <dt className="text-ink-muted">Reason</dt>
              <dd className="mt-0.5 text-ink-primary">{reconciliation.reason}</dd>
            </div>
            {reconciliation.resolution_notes && (
              <div className="sm:col-span-2">
                <dt className="text-ink-muted">Existing Resolution Notes</dt>
                <dd className="mt-0.5 text-ink-secondary">
                  {reconciliation.resolution_notes}
                </dd>
              </div>
            )}
          </dl>

          {canReconcile && (
            <form onSubmit={handleSubmit} className="space-y-3 border-t border-border-subtle pt-4">
              <div>
                <label
                  htmlFor="recon-next-status"
                  className="block text-xs font-medium text-ink-secondary"
                >
                  Update Status
                </label>
                <select
                  id="recon-next-status"
                  value={nextStatus}
                  onChange={(e) =>
                    setNextStatus(e.target.value as ReconciliationUpdateStatus)
                  }
                  className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
                >
                  {TRANSITION_OPTIONS.map((opt) => (
                    <option key={opt} value={opt}>
                      {opt}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="recon-notes"
                  className="block text-xs font-medium text-ink-secondary"
                >
                  Resolution Notes
                </label>
                <textarea
                  id="recon-notes"
                  rows={3}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Document verification findings or operator action taken..."
                  className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
                {reconciliation.payment_intent_id ? (
                  <button
                    type="button"
                    disabled={submitting || queryingIntent}
                    onClick={() => void handleQueryIntent()}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-xs font-medium text-ink-primary hover:bg-surface-hover disabled:opacity-50"
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    {queryingIntent
                      ? "Querying provider..."
                      : "Reconcile Intent Status"}
                  </button>
                ) : (
                  <span />
                )}

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={submitting || queryingIntent}
                    onClick={handleClose}
                    className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={submitting || queryingIntent}
                    className="rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
                  >
                    {submitting ? "Updating..." : "Save Resolution"}
                  </button>
                </div>
              </div>
            </form>
          )}
        </div>
      )}
    </Modal>
  );
}
