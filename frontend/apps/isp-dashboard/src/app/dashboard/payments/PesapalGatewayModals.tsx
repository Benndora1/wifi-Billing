"use client";

import type {
  GatewayAccount,
  GatewayAccountCreated,
  PesapalGatewayReadiness,
} from "@wiflow/types";
import { KeyRound, RefreshCw, ShieldCheck } from "lucide-react";
import { useState } from "react";

import {
  AlertBannerStrip,
  ConfirmDialog,
  ErrorBanner,
  Modal,
  StatusBadge,
} from "@/components/ui";
import {
  getPesapalGatewayReadiness,
  registerPesapalGateway,
  registerPesapalGatewayIpn,
  rotatePesapalGatewayCredentials,
} from "@/lib/api/payments";

export interface RegisterPesapalGatewayModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (created: GatewayAccountCreated) => void;
}

export function RegisterPesapalGatewayModal({
  open,
  onClose,
  onCreated,
}: RegisterPesapalGatewayModalProps) {
  const [environment, setEnvironment] = useState<"SANDBOX" | "PRODUCTION">("SANDBOX");
  const [callbackBaseUrl, setCallbackBaseUrl] = useState("https://api.example.com");
  const [ipnType, setIpnType] = useState<"GET" | "POST">("GET");
  const [branch, setBranch] = useState("");
  const [registerIpnImmediately, setRegisterIpnImmediately] = useState(true);
  const [consumerKey, setConsumerKey] = useState("");
  const [consumerSecret, setConsumerSecret] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function clearSecrets() {
    setConsumerKey("");
    setConsumerSecret("");
  }

  function handleClose() {
    clearSecrets();
    setError(null);
    onClose();
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!callbackBaseUrl.trim() || !consumerKey.trim() || !consumerSecret.trim()) {
      setError("Callback base URL, consumer key, and consumer secret are required.");
      return;
    }

    setSubmitting(true);
    setError(null);

    const payload = {
      environment,
      consumer_key: consumerKey.trim(),
      consumer_secret: consumerSecret.trim(),
      callback_base_url: callbackBaseUrl.trim(),
      ipn_notification_type: ipnType,
      branch: branch.trim() || null,
      register_ipn_immediately: registerIpnImmediately,
    };

    // Immediately wipe write-only secrets from React state before awaiting network.
    clearSecrets();

    const res = await registerPesapalGateway(payload);
    setSubmitting(false);

    if (!res.ok || !res.data) {
      setError(res.error || "Unable to register Pesapal gateway.");
      return;
    }

    onCreated(res.data);
    onClose();
  }

  return (
    <Modal
      open={open}
      title="Register Pesapal API 3.0 Gateway"
      description="Credentials are encrypted with AES-256-GCM at rest and never returned by the API."
      onClose={handleClose}
      disabled={submitting}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && <ErrorBanner message={error} />}

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="pesapal-env"
              className="block text-xs font-medium text-ink-secondary"
            >
              Environment
            </label>
            <select
              id="pesapal-env"
              value={environment}
              onChange={(e) =>
                setEnvironment(e.target.value as "SANDBOX" | "PRODUCTION")
              }
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            >
              <option value="SANDBOX">SANDBOX</option>
              <option value="PRODUCTION">PRODUCTION</option>
            </select>
          </div>
          <div>
            <label
              htmlFor="pesapal-ipn-type"
              className="block text-xs font-medium text-ink-secondary"
            >
              IPN Notification Type
            </label>
            <select
              id="pesapal-ipn-type"
              value={ipnType}
              onChange={(e) => setIpnType(e.target.value as "GET" | "POST")}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            >
              <option value="GET">GET</option>
              <option value="POST">POST</option>
            </select>
          </div>
        </div>

        <div>
          <label
            htmlFor="pesapal-cb-base"
            className="block text-xs font-medium text-ink-secondary"
          >
            Callback Base URL (HTTPS) *
          </label>
          <input
            id="pesapal-cb-base"
            type="url"
            required
            value={callbackBaseUrl}
            onChange={(e) => setCallbackBaseUrl(e.target.value)}
            placeholder="https://api.yourisp.co.ke"
            className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
          />
        </div>

        <div>
          <label
            htmlFor="pesapal-branch"
            className="block text-xs font-medium text-ink-secondary"
          >
            Branch / Merchant Label (optional)
          </label>
          <input
            id="pesapal-branch"
            type="text"
            value={branch}
            onChange={(e) => setBranch(e.target.value)}
            placeholder="Nairobi HQ"
            className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="pesapal-consumer-key"
              className="block text-xs font-medium text-ink-secondary"
            >
              Consumer Key (write-only) *
            </label>
            <input
              id="pesapal-consumer-key"
              type="password"
              autoComplete="off"
              required
              value={consumerKey}
              onChange={(e) => setConsumerKey(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div>
            <label
              htmlFor="pesapal-consumer-secret"
              className="block text-xs font-medium text-ink-secondary"
            >
              Consumer Secret (write-only) *
            </label>
            <input
              id="pesapal-consumer-secret"
              type="password"
              autoComplete="off"
              required
              value={consumerSecret}
              onChange={(e) => setConsumerSecret(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-xs text-ink-secondary">
          <input
            type="checkbox"
            checked={registerIpnImmediately}
            onChange={(e) => setRegisterIpnImmediately(e.target.checked)}
            className="rounded border-border-strong"
          />
          Register IPN URL with Pesapal immediately
        </label>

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
            className="rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {submitting ? "Registering..." : "Register Pesapal Gateway"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export interface PesapalReadinessModalProps {
  gateway: GatewayAccount | null;
  initialReadiness: PesapalGatewayReadiness | null;
  canManage: boolean;
  onClose: () => void;
  onUpdated: () => void;
}

export function PesapalReadinessModal({
  gateway,
  initialReadiness,
  canManage,
  onClose,
  onUpdated,
}: PesapalReadinessModalProps) {
  const [readiness, setReadiness] = useState<PesapalGatewayReadiness | null>(
    initialReadiness
  );
  const [probing, setProbing] = useState(false);
  const [syncingIpn, setSyncingIpn] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const activeReadiness =
    readiness && gateway && readiness.gateway_account_id === gateway.id
      ? readiness
      : initialReadiness;

  async function handleCheckReadiness(probeCredentials: boolean) {
    if (!gateway) return;
    setProbing(true);
    setError(null);
    setNotice(null);
    const res = await getPesapalGatewayReadiness(gateway.id, probeCredentials);
    setProbing(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to evaluate Pesapal gateway readiness.");
      return;
    }
    setReadiness(res.data);
    setNotice(
      probeCredentials
        ? "Live credential probe completed against Pesapal."
        : "Readiness refreshed."
    );
  }

  async function handleSyncIpn() {
    if (!gateway) return;
    setSyncingIpn(true);
    setError(null);
    setNotice(null);
    const res = await registerPesapalGatewayIpn(gateway.id);
    setSyncingIpn(false);
    if (!res.ok) {
      setError(res.error || "Unable to register IPN with Pesapal.");
      return;
    }
    setNotice("Pesapal IPN registration synchronized.");
    onUpdated();
    await handleCheckReadiness(false);
  }

  function handleClose() {
    setError(null);
    setNotice(null);
    onClose();
  }

  return (
    <Modal
      open={Boolean(gateway)}
      title="Pesapal Gateway Readiness"
      description={
        gateway
          ? `${gateway.environment} · Key v${gateway.key_version} · ${gateway.callback_base_url}`
          : undefined
      }
      onClose={handleClose}
      disabled={probing || syncingIpn}
    >
      {gateway && (
        <div className="space-y-4">
          {error && <ErrorBanner message={error} />}
          {notice && <AlertBannerStrip variant="success" title={notice} />}

          {activeReadiness ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border-subtle bg-surface-subtle p-3.5">
                <div>
                  <p className="text-xs font-medium text-ink-muted">Readiness Status</p>
                  <div className="mt-1 flex items-center gap-2">
                    <StatusBadge
                      label={activeReadiness.status}
                      tone={
                        activeReadiness.checkout_allowed
                          ? "success"
                          : activeReadiness.status === "PRODUCTION_PENDING_APPROVAL"
                            ? "warning"
                            : "danger"
                      }
                      dot
                    />
                    <StatusBadge
                      label={
                        activeReadiness.checkout_allowed
                          ? "Checkout Allowed"
                          : "Checkout Blocked"
                      }
                      tone={activeReadiness.checkout_allowed ? "success" : "warning"}
                    />
                  </div>
                </div>
              </div>

              <p className="text-xs leading-relaxed text-ink-secondary">
                {activeReadiness.reason}
              </p>

              <dl className="grid gap-3 rounded-lg border border-border-subtle bg-surface-card p-3.5 text-xs sm:grid-cols-2">
                <div>
                  <dt className="text-ink-muted">IPN Registered</dt>
                  <dd className="mt-0.5 font-medium text-ink-primary">
                    {activeReadiness.has_ipn_id ? "Yes" : "No"}
                  </dd>
                </div>
                <div>
                  <dt className="text-ink-muted">IPN ID</dt>
                  <dd className="mt-0.5 font-mono text-ink-primary">
                    {activeReadiness.ipn_id || "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-ink-muted">IPN Notification Type</dt>
                  <dd className="mt-0.5 text-ink-primary">
                    {activeReadiness.ipn_notification_type || "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-ink-muted">Production Approval</dt>
                  <dd className="mt-0.5 text-ink-primary">
                    {activeReadiness.production_approval_granted
                      ? "Granted"
                      : "Pending written approval"}
                  </dd>
                </div>
                {activeReadiness.ipn_last_error && (
                  <div className="sm:col-span-2">
                    <dt className="text-ink-muted">Last IPN Error</dt>
                    <dd className="mt-0.5 text-[var(--wf-status-danger-fg)]">
                      {activeReadiness.ipn_last_error}
                    </dd>
                  </div>
                )}
              </dl>
            </div>
          ) : (
            <p className="text-xs text-ink-muted">
              No readiness snapshot loaded yet. Click Refresh or Probe Credentials below.
            </p>
          )}

          <div className="flex flex-wrap items-center justify-end gap-2 pt-2">
            <button
              type="button"
              disabled={probing || syncingIpn}
              onClick={() => void handleCheckReadiness(true)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-3 py-1.5 text-xs font-medium text-ink-primary hover:bg-surface-hover disabled:opacity-50"
            >
              <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
              {probing ? "Probing..." : "Probe Credentials"}
            </button>
            {canManage && (
              <button
                type="button"
                disabled={probing || syncingIpn}
                onClick={() => void handleSyncIpn()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                {syncingIpn ? "Syncing IPN..." : "Sync IPN"}
              </button>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

export interface RotatePesapalCredentialsModalProps {
  gateway: GatewayAccount | null;
  onClose: () => void;
  onRotated: (updated: GatewayAccount) => void;
}

export function RotatePesapalCredentialsModal({
  gateway,
  onClose,
  onRotated,
}: RotatePesapalCredentialsModalProps) {
  const [consumerKey, setConsumerKey] = useState("");
  const [consumerSecret, setConsumerSecret] = useState("");
  const [validateWithProvider, setValidateWithProvider] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function wipeSecrets() {
    setConsumerKey("");
    setConsumerSecret("");
  }

  function handleClose() {
    wipeSecrets();
    setConfirmOpen(false);
    setError(null);
    onClose();
  }

  function handleRequestRotate(e: React.FormEvent) {
    e.preventDefault();
    if (!consumerKey.trim() || !consumerSecret.trim()) {
      setError("Both new consumer key and new consumer secret are required.");
      return;
    }
    setError(null);
    setConfirmOpen(true);
  }

  async function executeRotate() {
    if (!gateway) return;
    setSubmitting(true);
    setError(null);
    const payload = {
      consumer_key: consumerKey.trim(),
      consumer_secret: consumerSecret.trim(),
      validate_with_provider: validateWithProvider,
    };
    // Wipe write-only secrets before awaiting response.
    wipeSecrets();
    setConfirmOpen(false);

    const res = await rotatePesapalGatewayCredentials(gateway.id, payload);
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to rotate Pesapal credentials.");
      return;
    }
    onRotated(res.data);
    onClose();
  }

  return (
    <>
      <Modal
        open={Boolean(gateway)}
        title="Rotate Pesapal Credentials"
        description={
          gateway
            ? `Replaces encrypted credentials for ${gateway.environment} gateway (current key v${gateway.key_version}).`
            : undefined
        }
        onClose={handleClose}
        disabled={submitting}
      >
        <form onSubmit={handleRequestRotate} className="space-y-4">
          {error && <ErrorBanner message={error} />}

          <div>
            <label
              htmlFor="rotate-pesapal-key"
              className="block text-xs font-medium text-ink-secondary"
            >
              New Consumer Key (write-only) *
            </label>
            <input
              id="rotate-pesapal-key"
              type="password"
              autoComplete="off"
              required
              value={consumerKey}
              onChange={(e) => setConsumerKey(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>

          <div>
            <label
              htmlFor="rotate-pesapal-secret"
              className="block text-xs font-medium text-ink-secondary"
            >
              New Consumer Secret (write-only) *
            </label>
            <input
              id="rotate-pesapal-secret"
              type="password"
              autoComplete="off"
              required
              value={consumerSecret}
              onChange={(e) => setConsumerSecret(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>

          <label className="flex items-center gap-2 text-xs text-ink-secondary">
            <input
              type="checkbox"
              checked={validateWithProvider}
              onChange={(e) => setValidateWithProvider(e.target.checked)}
              className="rounded border-border-strong"
            />
            Validate credentials against Pesapal before saving
          </label>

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
              <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
              {submitting ? "Rotating..." : "Rotate Credentials"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmOpen}
        title="Confirm Pesapal credential rotation"
        description="This immediately replaces the stored encrypted consumer key and secret and increments the key version."
        confirmLabel="Rotate Credentials"
        variant="danger"
        loading={submitting}
        onConfirm={() => void executeRotate()}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}
