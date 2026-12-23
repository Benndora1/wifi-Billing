"use client";

import type { NetworkAccount, RadiusAccountSyncResult } from "@wiflow/types";
import { RefreshCw } from "lucide-react";
import { useState } from "react";

import { ConfirmDialog, ErrorBanner, Modal } from "@/components/ui";
import { syncRadiusAccount } from "@/lib/api/customers";

export interface RadiusAccountSyncModalProps {
  account: NetworkAccount | null;
  onClose: () => void;
  onSynced: (result: RadiusAccountSyncResult) => void;
}

export function RadiusAccountSyncModal({
  account,
  onClose,
  onSynced,
}: RadiusAccountSyncModalProps) {
  const [networkPassword, setNetworkPassword] = useState("");
  const [simultaneousUse, setSimultaneousUse] = useState("1");
  const [framedIp, setFramedIp] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function wipeSecret() {
    setNetworkPassword("");
  }

  function handleClose() {
    wipeSecret();
    setConfirmOpen(false);
    setError(null);
    onClose();
  }

  function handleFormSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (networkPassword.trim().length < 6) {
      setError("Network password must be at least 6 characters.");
      return;
    }
    const simUse = Number(simultaneousUse);
    if (!Number.isInteger(simUse) || simUse < 1 || simUse > 100) {
      setError("Simultaneous-Use must be an integer between 1 and 100.");
      return;
    }
    setError(null);
    setConfirmOpen(true);
  }

  async function executeSync() {
    if (!account) return;
    setSubmitting(true);
    setError(null);
    const payload = {
      network_password: networkPassword,
      simultaneous_use: Number(simultaneousUse),
      framed_ip_address: framedIp.trim() || null,
    };
    // Immediately clear write-only secret before network request.
    wipeSecret();
    setConfirmOpen(false);

    const res = await syncRadiusAccount(account.id, payload);
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to synchronize RADIUS account.");
      return;
    }
    setFramedIp("");
    onSynced(res.data);
    onClose();
  }

  return (
    <>
      <Modal
        open={Boolean(account)}
        title="Sync RADIUS Network Account"
        description={
          account
            ? `${account.username} (${account.account_type}) · Pushes FreeRADIUS radcheck/radreply attributes.`
            : undefined
        }
        onClose={handleClose}
        disabled={submitting}
      >
        <form onSubmit={handleFormSubmit} className="space-y-4">
          {error && <ErrorBanner message={error} />}

          <div>
            <label
              htmlFor="radius-sync-password"
              className="block text-xs font-medium text-ink-secondary"
            >
              Network Password (write-only, min 6 chars) *
            </label>
            <input
              id="radius-sync-password"
              type="password"
              autoComplete="off"
              required
              minLength={6}
              value={networkPassword}
              onChange={(e) => setNetworkPassword(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label
                htmlFor="radius-sync-sim-use"
                className="block text-xs font-medium text-ink-secondary"
              >
                Simultaneous-Use (1–100)
              </label>
              <input
                id="radius-sync-sim-use"
                type="number"
                min={1}
                max={100}
                value={simultaneousUse}
                onChange={(e) => setSimultaneousUse(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>

            <div>
              <label
                htmlFor="radius-sync-framed-ip"
                className="block text-xs font-medium text-ink-secondary"
              >
                Static Framed IP (optional)
              </label>
              <input
                id="radius-sync-framed-ip"
                type="text"
                placeholder="10.10.20.5"
                value={framedIp}
                onChange={(e) => setFramedIp(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 font-mono text-sm text-ink-primary"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              disabled={submitting}
              onClick={handleClose}
              className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {submitting ? "Syncing..." : "Sync to RADIUS"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmOpen}
        title="Confirm FreeRADIUS account sync"
        description={`Update FreeRADIUS radcheck/radreply attributes for ${account?.username || "this account"}?`}
        confirmLabel="Sync Account"
        variant="primary"
        loading={submitting}
        onConfirm={() => void executeSync()}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}
