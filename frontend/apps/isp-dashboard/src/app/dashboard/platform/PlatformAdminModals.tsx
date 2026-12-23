"use client";

import type {
  SaasPlan,
  TenantSummary,
  TenantWorkspace,
} from "@wiflow/types";
import { useState } from "react";

import { ConfirmDialog, ErrorBanner, Modal } from "@/components/ui";
import {
  createSaasPlan,
  onboardPlatformTenant,
  updatePlatformTenantStatus,
  updatePlatformTenantSubscription,
} from "@/lib/api/platform";

export interface OnboardTenantModalProps {
  open: boolean;
  plans: SaasPlan[];
  onClose: () => void;
  onOnboarded: (workspace: TenantWorkspace) => void;
}

export function OnboardTenantModal({
  open,
  plans,
  onClose,
  onOnboarded,
}: OnboardTenantModalProps) {
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [countryCode, setCountryCode] = useState("KE");
  const [currencyCode, setCurrencyCode] = useState("KES");
  const [timezone, setTimezone] = useState("Africa/Nairobi");
  const [planCode, setPlanCode] = useState(plans[0]?.code || "");
  const [subStatus, setSubStatus] = useState<"TRIAL" | "ACTIVE">("TRIAL");
  const [ownerEmail, setOwnerEmail] = useState("");
  const [ownerName, setOwnerName] = useState("");
  const [ownerPassword, setOwnerPassword] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const effectivePlanCode = planCode || plans[0]?.code || "";

  function wipePassword() {
    setOwnerPassword("");
  }

  function handleClose() {
    wipePassword();
    setConfirmOpen(false);
    setError(null);
    onClose();
  }

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!effectivePlanCode) {
      setError("Select a SaaS plan before onboarding a tenant.");
      return;
    }
    if (ownerPassword && ownerPassword.length < 10) {
      setError("Optional owner password must be at least 10 characters.");
      return;
    }
    setError(null);
    setConfirmOpen(true);
  }

  async function executeOnboard() {
    setSubmitting(true);
    setError(null);
    const payload = {
      name: name.trim(),
      slug: slug.trim().toLowerCase(),
      country_code: countryCode.trim().toUpperCase(),
      currency_code: currencyCode.trim().toUpperCase(),
      timezone: timezone.trim(),
      saas_plan_code: effectivePlanCode,
      subscription_status: subStatus,
      owner_email: ownerEmail.trim(),
      owner_full_name: ownerName.trim() || null,
      owner_password: ownerPassword || null,
    };
    wipePassword();
    setConfirmOpen(false);

    const res = await onboardPlatformTenant(payload);
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to onboard ISP tenant.");
      return;
    }
    setName("");
    setSlug("");
    setOwnerEmail("");
    setOwnerName("");
    onOnboarded(res.data);
    onClose();
  }

  return (
    <>
      <Modal
        open={open}
        title="Onboard ISP Tenant"
        description="Creates a new isolated ISP tenant workspace, owner membership, and SaaS subscription."
        onClose={handleClose}
        disabled={submitting}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && <ErrorBanner message={error} />}

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="onb-name" className="block text-xs font-medium text-ink-secondary">
                ISP Name *
              </label>
              <input
                id="onb-name"
                type="text"
                required
                minLength={2}
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>
            <div>
              <label htmlFor="onb-slug" className="block text-xs font-medium text-ink-secondary">
                Tenant Slug *
              </label>
              <input
                id="onb-slug"
                type="text"
                required
                minLength={2}
                placeholder="savannah-fiber"
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 font-mono text-sm text-ink-primary"
              />
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            <div>
              <label htmlFor="onb-country" className="block text-xs font-medium text-ink-secondary">
                Country (ISO2) *
              </label>
              <input
                id="onb-country"
                type="text"
                required
                minLength={2}
                maxLength={2}
                value={countryCode}
                onChange={(e) => setCountryCode(e.target.value.toUpperCase())}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 font-mono text-sm text-ink-primary"
              />
            </div>
            <div>
              <label htmlFor="onb-currency" className="block text-xs font-medium text-ink-secondary">
                Currency (ISO3) *
              </label>
              <input
                id="onb-currency"
                type="text"
                required
                minLength={3}
                maxLength={3}
                value={currencyCode}
                onChange={(e) => setCurrencyCode(e.target.value.toUpperCase())}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 font-mono text-sm text-ink-primary"
              />
            </div>
            <div>
              <label htmlFor="onb-tz" className="block text-xs font-medium text-ink-secondary">
                Timezone *
              </label>
              <input
                id="onb-tz"
                type="text"
                required
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="onb-plan" className="block text-xs font-medium text-ink-secondary">
                SaaS Plan *
              </label>
              <select
                id="onb-plan"
                required
                value={effectivePlanCode}
                onChange={(e) => setPlanCode(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              >
                {plans.length === 0 ? (
                  <option value="">No SaaS plans available</option>
                ) : (
                  plans.map((p) => (
                    <option key={p.id} value={p.code}>
                      {p.name} ({p.currency_code} {p.monthly_price}/mo)
                    </option>
                  ))
                )}
              </select>
            </div>
            <div>
              <label htmlFor="onb-sub-status" className="block text-xs font-medium text-ink-secondary">
                Initial Subscription Status
              </label>
              <select
                id="onb-sub-status"
                value={subStatus}
                onChange={(e) => setSubStatus(e.target.value as "TRIAL" | "ACTIVE")}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              >
                <option value="TRIAL">TRIAL</option>
                <option value="ACTIVE">ACTIVE</option>
              </select>
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="onb-owner-email" className="block text-xs font-medium text-ink-secondary">
                Owner Email *
              </label>
              <input
                id="onb-owner-email"
                type="email"
                required
                value={ownerEmail}
                onChange={(e) => setOwnerEmail(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>
            <div>
              <label htmlFor="onb-owner-name" className="block text-xs font-medium text-ink-secondary">
                Owner Full Name (optional)
              </label>
              <input
                id="onb-owner-name"
                type="text"
                value={ownerName}
                onChange={(e) => setOwnerName(e.target.value)}
                className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
              />
            </div>
          </div>

          <div>
            <label htmlFor="onb-owner-password" className="block text-xs font-medium text-ink-secondary">
              Initial Owner Password (optional, write-only, min 10 chars)
            </label>
            <input
              id="onb-owner-password"
              type="password"
              autoComplete="new-password"
              value={ownerPassword}
              onChange={(e) => setOwnerPassword(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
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
              disabled={submitting || !effectivePlanCode}
              className="rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
            >
              {submitting ? "Onboarding..." : "Onboard Tenant"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmOpen}
        title="Confirm ISP tenant onboarding"
        description={`Create tenant "${name}" (${slug}) on plan ${effectivePlanCode} with owner ${ownerEmail}?`}
        confirmLabel="Confirm Onboard"
        variant="primary"
        loading={submitting}
        onConfirm={() => void executeOnboard()}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}

export interface TenantStatusModalProps {
  tenant: TenantSummary | null;
  onClose: () => void;
  onUpdated: (updated: TenantSummary) => void;
}

export function TenantStatusModal({
  tenant,
  onClose,
  onUpdated,
}: TenantStatusModalProps) {
  const [status, setStatus] = useState<"PENDING" | "ACTIVE" | "SUSPENDED" | "CLOSED">(
    (tenant?.status as "PENDING" | "ACTIVE" | "SUSPENDED" | "CLOSED") || "ACTIVE"
  );
  const [reason, setReason] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (reason.trim().length < 3) {
      setError("Audit reason (min 3 characters) is required.");
      return;
    }
    setError(null);
    setConfirmOpen(true);
  }

  async function executeUpdate() {
    if (!tenant) return;
    setSubmitting(true);
    setConfirmOpen(false);
    const res = await updatePlatformTenantStatus(tenant.id, {
      status,
      reason: reason.trim(),
    });
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to update tenant status.");
      return;
    }
    onUpdated(res.data);
    onClose();
  }

  return (
    <>
      <Modal
        open={Boolean(tenant)}
        title={`Update Tenant Status: ${tenant?.name || ""}`}
        description="Status changes are recorded in the platform audit log."
        onClose={onClose}
        disabled={submitting}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && <ErrorBanner message={error} />}
          <div>
            <label htmlFor="t-status" className="block text-xs font-medium text-ink-secondary">
              Target Status
            </label>
            <select
              id="t-status"
              value={status}
              onChange={(e) =>
                setStatus(e.target.value as "PENDING" | "ACTIVE" | "SUSPENDED" | "CLOSED")
              }
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            >
              <option value="ACTIVE">ACTIVE</option>
              <option value="PENDING">PENDING</option>
              <option value="SUSPENDED">SUSPENDED</option>
              <option value="CLOSED">CLOSED</option>
            </select>
          </div>
          <div>
            <label htmlFor="t-status-reason" className="block text-xs font-medium text-ink-secondary">
              Audit Reason *
            </label>
            <textarea
              id="t-status-reason"
              rows={2}
              required
              minLength={3}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
            >
              {submitting ? "Updating..." : "Update Status"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmOpen}
        title="Confirm tenant status change"
        description={`Change status of "${tenant?.name || ""}" to ${status}?`}
        confirmLabel="Confirm Status"
        variant={status === "SUSPENDED" || status === "CLOSED" ? "danger" : "primary"}
        loading={submitting}
        onConfirm={() => void executeUpdate()}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}

export interface TenantSubscriptionModalProps {
  tenant: TenantSummary | null;
  plans: SaasPlan[];
  onClose: () => void;
  onUpdated: (updated: TenantSummary) => void;
}

export function TenantSubscriptionModal({
  tenant,
  plans,
  onClose,
  onUpdated,
}: TenantSubscriptionModalProps) {
  const [planCode, setPlanCode] = useState(
    tenant?.subscription?.plan_code || plans[0]?.code || ""
  );
  const [status, setStatus] = useState<
    "TRIAL" | "ACTIVE" | "PAST_DUE" | "SUSPENDED" | "CANCELLED"
  >(
    (tenant?.subscription?.status as
      | "TRIAL"
      | "ACTIVE"
      | "PAST_DUE"
      | "SUSPENDED"
      | "CANCELLED") || "ACTIVE"
  );
  const [reason, setReason] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!planCode || reason.trim().length < 3) {
      setError("SaaS plan and audit reason (min 3 characters) are required.");
      return;
    }
    setError(null);
    setConfirmOpen(true);
  }

  async function executeUpdate() {
    if (!tenant) return;
    setSubmitting(true);
    setConfirmOpen(false);
    const res = await updatePlatformTenantSubscription(tenant.id, {
      saas_plan_code: planCode,
      status,
      reason: reason.trim(),
    });
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to update tenant subscription.");
      return;
    }
    onUpdated(res.data);
    onClose();
  }

  return (
    <>
      <Modal
        open={Boolean(tenant)}
        title={`Update SaaS Plan: ${tenant?.name || ""}`}
        onClose={onClose}
        disabled={submitting}
      >
        <form onSubmit={handleSubmit} className="space-y-4">
          {error && <ErrorBanner message={error} />}
          <div>
            <label htmlFor="tsub-plan" className="block text-xs font-medium text-ink-secondary">
              SaaS Plan
            </label>
            <select
              id="tsub-plan"
              value={planCode}
              onChange={(e) => setPlanCode(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            >
              {plans.map((p) => (
                <option key={p.id} value={p.code}>
                  {p.name} ({p.currency_code} {p.monthly_price}/mo)
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="tsub-status" className="block text-xs font-medium text-ink-secondary">
              Subscription Status
            </label>
            <select
              id="tsub-status"
              value={status}
              onChange={(e) =>
                setStatus(
                  e.target.value as
                    | "TRIAL"
                    | "ACTIVE"
                    | "PAST_DUE"
                    | "SUSPENDED"
                    | "CANCELLED"
                )
              }
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            >
              <option value="ACTIVE">ACTIVE</option>
              <option value="TRIAL">TRIAL</option>
              <option value="PAST_DUE">PAST_DUE</option>
              <option value="SUSPENDED">SUSPENDED</option>
              <option value="CANCELLED">CANCELLED</option>
            </select>
          </div>
          <div>
            <label htmlFor="tsub-reason" className="block text-xs font-medium text-ink-secondary">
              Audit Reason *
            </label>
            <textarea
              id="tsub-reason"
              rows={2}
              required
              minLength={3}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
            >
              {submitting ? "Updating..." : "Save Plan"}
            </button>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmOpen}
        title="Confirm SaaS subscription update"
        description={`Assign plan "${planCode}" (${status}) to "${tenant?.name || ""}"?`}
        confirmLabel="Confirm Plan Update"
        variant="primary"
        loading={submitting}
        onConfirm={() => void executeUpdate()}
        onCancel={() => setConfirmOpen(false)}
      />
    </>
  );
}

export interface CreateSaasPlanModalProps {
  open: boolean;
  onClose: () => void;
  onCreated: (plan: SaasPlan) => void;
}

export function CreateSaasPlanModal({
  open,
  onClose,
  onCreated,
}: CreateSaasPlanModalProps) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [price, setPrice] = useState("5000.00");
  const [currency, setCurrency] = useState("KES");
  const [maxRouters, setMaxRouters] = useState("5");
  const [maxSites, setMaxSites] = useState("2");
  const [maxSubscribers, setMaxSubscribers] = useState("500");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    const res = await createSaasPlan({
      code: code.trim().toLowerCase(),
      name: name.trim(),
      monthly_price: price.trim(),
      currency_code: currency.trim().toUpperCase(),
      max_routers: Number(maxRouters) || 5,
      max_sites: Number(maxSites) || 2,
      max_active_subscribers: Number(maxSubscribers) || 500,
    });
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to create SaaS plan.");
      return;
    }
    setCode("");
    setName("");
    onCreated(res.data);
    onClose();
  }

  return (
    <Modal
      open={open}
      title="Create SaaS Plan"
      onClose={onClose}
      disabled={submitting}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && <ErrorBanner message={error} />}
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="plan-code" className="block text-xs font-medium text-ink-secondary">
              Plan Code *
            </label>
            <input
              id="plan-code"
              type="text"
              required
              placeholder="growth_ke"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 font-mono text-sm text-ink-primary"
            />
          </div>
          <div>
            <label htmlFor="plan-name" className="block text-xs font-medium text-ink-secondary">
              Plan Name *
            </label>
            <input
              id="plan-name"
              type="text"
              required
              placeholder="Growth"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="plan-price" className="block text-xs font-medium text-ink-secondary">
              Monthly Price *
            </label>
            <input
              id="plan-price"
              type="text"
              required
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div>
            <label htmlFor="plan-currency" className="block text-xs font-medium text-ink-secondary">
              Currency *
            </label>
            <input
              id="plan-currency"
              type="text"
              required
              minLength={3}
              maxLength={3}
              value={currency}
              onChange={(e) => setCurrency(e.target.value.toUpperCase())}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 font-mono text-sm text-ink-primary"
            />
          </div>
        </div>
        <div className="grid gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="plan-routers" className="block text-xs font-medium text-ink-secondary">
              Max Routers
            </label>
            <input
              id="plan-routers"
              type="number"
              min={1}
              value={maxRouters}
              onChange={(e) => setMaxRouters(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div>
            <label htmlFor="plan-sites" className="block text-xs font-medium text-ink-secondary">
              Max Sites
            </label>
            <input
              id="plan-sites"
              type="number"
              min={1}
              value={maxSites}
              onChange={(e) => setMaxSites(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div>
            <label htmlFor="plan-subs" className="block text-xs font-medium text-ink-secondary">
              Max Subscribers
            </label>
            <input
              id="plan-subs"
              type="number"
              min={1}
              value={maxSubscribers}
              onChange={(e) => setMaxSubscribers(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border-strong bg-surface-card px-3.5 py-2 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="rounded-lg bg-brand-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-brand-700 disabled:opacity-50"
          >
            {submitting ? "Creating..." : "Create Plan"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
