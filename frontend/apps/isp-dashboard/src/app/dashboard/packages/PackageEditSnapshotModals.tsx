"use client";

import type {
  BandwidthProfile,
  InternetPackage,
  PackageSnapshot,
} from "@wiflow/types";
import { useState } from "react";

import { ErrorBanner, Modal, StatusBadge, toneForStatus } from "@/components/ui";
import { updateInternetPackage } from "@/lib/api/packages";

export interface EditPackageModalProps {
  pkg: InternetPackage | null;
  profiles: BandwidthProfile[];
  onClose: () => void;
  onUpdated: (updated: InternetPackage) => void;
}

export function EditPackageModal({
  pkg,
  profiles,
  onClose,
  onUpdated,
}: EditPackageModalProps) {
  const [name, setName] = useState(pkg?.name || "");
  const [description, setDescription] = useState(pkg?.description || "");
  const [price, setPrice] = useState(pkg?.price || "");
  const [validityMinutes, setValidityMinutes] = useState(
    pkg?.validity_minutes !== null && pkg?.validity_minutes !== undefined
      ? String(pkg.validity_minutes)
      : ""
  );
  const [dataMb, setDataMb] = useState(
    pkg?.data_allowance_mb !== null && pkg?.data_allowance_mb !== undefined
      ? String(pkg.data_allowance_mb)
      : ""
  );
  const [concurrentLimit, setConcurrentLimit] = useState(
    pkg ? String(pkg.concurrent_session_limit) : "1"
  );
  const [profileId, setProfileId] = useState(pkg?.bandwidth_profile_id || "");
  const [status, setStatus] = useState<"DRAFT" | "ACTIVE" | "ARCHIVED">(
    (pkg?.status as "DRAFT" | "ACTIVE" | "ARCHIVED") || "ACTIVE"
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!pkg) return;
    setSubmitting(true);
    setError(null);

    const payload: Record<string, unknown> = {
      name: name.trim(),
      description: description.trim() || null,
      price: price.trim(),
      validity_minutes: validityMinutes.trim() ? Number(validityMinutes) : null,
      data_allowance_mb: dataMb.trim() ? Number(dataMb) : null,
      concurrent_session_limit: Number(concurrentLimit) || 1,
      status,
    };
    if (profileId && profileId !== pkg.bandwidth_profile_id) {
      payload.bandwidth_profile_id = profileId;
    }

    const res = await updateInternetPackage(pkg.id, payload);
    setSubmitting(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to update internet package.");
      return;
    }
    onUpdated(res.data);
    onClose();
  }

  return (
    <Modal
      open={Boolean(pkg)}
      title={`Edit Package: ${pkg?.name || ""}`}
      description={
        pkg ? `${pkg.code} · ${pkg.package_type} · Currency ${pkg.currency_code}` : undefined
      }
      onClose={onClose}
      disabled={submitting}
    >
      <form onSubmit={handleSubmit} className="space-y-4">
        {error && <ErrorBanner message={error} />}

        <div>
          <label
            htmlFor="edit-pkg-name"
            className="block text-xs font-medium text-ink-secondary"
          >
            Package Name *
          </label>
          <input
            id="edit-pkg-name"
            type="text"
            required
            minLength={2}
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
          />
        </div>

        <div>
          <label
            htmlFor="edit-pkg-desc"
            className="block text-xs font-medium text-ink-secondary"
          >
            Description
          </label>
          <textarea
            id="edit-pkg-desc"
            rows={2}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="edit-pkg-price"
              className="block text-xs font-medium text-ink-secondary"
            >
              Price ({pkg?.currency_code || "KES"}) *
            </label>
            <input
              id="edit-pkg-price"
              type="text"
              required
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>

          <div>
            <label
              htmlFor="edit-pkg-profile"
              className="block text-xs font-medium text-ink-secondary"
            >
              Bandwidth Profile
            </label>
            <select
              id="edit-pkg-profile"
              value={profileId}
              onChange={(e) => setProfileId(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            >
              {profiles
                .filter((p) => p.status === "ACTIVE" || p.id === pkg?.bandwidth_profile_id)
                .map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.download_kbps}k / {p.upload_kbps}k)
                    {p.status !== "ACTIVE" ? ` [${p.status}]` : ""}
                  </option>
                ))}
            </select>
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <div>
            <label
              htmlFor="edit-pkg-validity"
              className="block text-xs font-medium text-ink-secondary"
            >
              Validity (mins)
            </label>
            <input
              id="edit-pkg-validity"
              type="number"
              min={1}
              value={validityMinutes}
              onChange={(e) => setValidityMinutes(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
          <div>
            <label
              htmlFor="edit-pkg-data"
              className="block text-xs font-medium text-ink-secondary"
            >
              Data Limit (MB)
            </label>
            <input
              id="edit-pkg-data"
              type="number"
              min={1}
              disabled={pkg?.is_unlimited}
              value={dataMb}
              onChange={(e) => setDataMb(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary disabled:opacity-50"
            />
          </div>
          <div>
            <label
              htmlFor="edit-pkg-devices"
              className="block text-xs font-medium text-ink-secondary"
            >
              Max Devices
            </label>
            <input
              id="edit-pkg-devices"
              type="number"
              min={1}
              max={100}
              value={concurrentLimit}
              onChange={(e) => setConcurrentLimit(e.target.value)}
              className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
            />
          </div>
        </div>

        <div>
          <label
            htmlFor="edit-pkg-status"
            className="block text-xs font-medium text-ink-secondary"
          >
            Status
          </label>
          <select
            id="edit-pkg-status"
            value={status}
            onChange={(e) =>
              setStatus(e.target.value as "DRAFT" | "ACTIVE" | "ARCHIVED")
            }
            className="mt-1 w-full rounded-lg border border-border-strong bg-surface-card px-3 py-2 text-sm text-ink-primary"
          >
            <option value="ACTIVE">ACTIVE</option>
            <option value="DRAFT">DRAFT</option>
            <option value="ARCHIVED">ARCHIVED</option>
          </select>
        </div>

        <div className="flex justify-end gap-2 pt-2">
          <button
            type="button"
            disabled={submitting}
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
            {submitting ? "Saving..." : "Save Package"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export interface SnapshotInspectorModalProps {
  snapshot: PackageSnapshot | null;
  onClose: () => void;
}

export function SnapshotInspectorModal({
  snapshot,
  onClose,
}: SnapshotInspectorModalProps) {
  return (
    <Modal
      open={Boolean(snapshot)}
      title="Immutable Package Snapshot"
      description={
        snapshot
          ? `${snapshot.package_name} (v${snapshot.package_version}) · Snapshot ${snapshot.id.slice(0, 12)}…`
          : undefined
      }
      onClose={onClose}
    >
      {snapshot && (
        <dl className="grid gap-3 rounded-xl border border-border-subtle bg-surface-subtle p-4 text-xs sm:grid-cols-2">
          <div>
            <dt className="text-ink-muted">Package Code / Type</dt>
            <dd className="mt-0.5 font-mono text-ink-primary">
              {snapshot.package_code} · {snapshot.package_type}
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Price</dt>
            <dd className="mt-0.5 font-semibold text-ink-primary">
              {snapshot.currency_code} {snapshot.price}
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Bandwidth (D / U)</dt>
            <dd className="mt-0.5 font-mono text-ink-primary">
              {snapshot.download_kbps}k / {snapshot.upload_kbps}k
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Burst (D / U)</dt>
            <dd className="mt-0.5 font-mono text-ink-primary">
              {snapshot.burst_download_kbps ?? "—"} / {snapshot.burst_upload_kbps ?? "—"}
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Max Devices</dt>
            <dd className="mt-0.5 text-ink-primary">
              {snapshot.concurrent_session_limit}
            </dd>
          </div>
          <div>
            <dt className="text-ink-muted">Validity Policy</dt>
            <dd className="mt-0.5">
              <StatusBadge
                label={snapshot.validity_start_policy}
                tone={toneForStatus("ACTIVE")}
              />
            </dd>
          </div>
          <div className="sm:col-span-2">
            <dt className="text-ink-muted">Snapshot ID</dt>
            <dd className="mt-0.5 break-all font-mono text-ink-secondary">
              {snapshot.id}
            </dd>
          </div>
        </dl>
      )}
    </Modal>
  );
}
