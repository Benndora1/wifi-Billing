"use client";

import type { BandwidthProfile, InternetPackage } from "@wiflow/types";
import { Camera, Gauge, Layers, Pencil, Wifi } from "lucide-react";

import {
  CardSkeleton,
  EmptyState,
  StatusBadge,
  toneForStatus,
} from "@/components/ui";

function formatRate(kbps: number): string {
  if (kbps >= 1000) {
    const mbps = kbps / 1000;
    return `${Number.isInteger(mbps) ? mbps : mbps.toFixed(1)} Mbps`;
  }
  return `${kbps} Kbps`;
}

function formatValidity(minutes: number | null): string {
  if (minutes === null) return "—";
  if (minutes % 1440 === 0) return `${minutes / 1440}d`;
  if (minutes % 60 === 0) return `${minutes / 60}h`;
  return `${minutes}m`;
}

function formatDataAllowance(pkg: InternetPackage): string {
  if (pkg.is_unlimited) return "Unlimited (FUP)";
  if (pkg.data_allowance_mb === null) return "—";
  if (pkg.data_allowance_mb >= 1024) {
    const gb = pkg.data_allowance_mb / 1024;
    return `${Number.isInteger(gb) ? gb : gb.toFixed(1)} GB`;
  }
  return `${pkg.data_allowance_mb} MB`;
}

export interface PackageCardGridProps {
  packages: InternetPackage[];
  profileById: Map<string, BandwidthProfile>;
  loading: boolean;
  canManage: boolean;
  onEdit: (pkg: InternetPackage) => void;
  onCreateSnapshot: (pkg: InternetPackage) => void;
  onToggleStatus: (pkg: InternetPackage) => void;
}

export function PackageCardGrid({
  packages,
  profileById,
  loading,
  canManage,
  onEdit,
  onCreateSnapshot,
  onToggleStatus,
}: PackageCardGridProps) {
  if (loading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading internet package cards"
        className="grid gap-4 md:grid-cols-2 lg:grid-cols-3"
      >
        {Array.from({ length: 3 }).map((_, idx) => (
          <CardSkeleton key={idx} />
        ))}
      </div>
    );
  }

  if (packages.length === 0) {
    return (
      <EmptyState
        icon={<Layers className="h-5 w-5" aria-hidden="true" />}
        title="No internet packages"
        description="Create an internet package linked to a bandwidth profile or adjust your filters."
      />
    );
  }

  return (
    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
      {packages.map((pkg) => {
        const profile = profileById.get(pkg.bandwidth_profile_id);
        const speedHero = profile ? formatRate(profile.download_kbps) : "—";
        const uploadRate = profile ? formatRate(profile.upload_kbps) : "—";
        const burstText =
          profile &&
          (profile.burst_download_kbps !== null || profile.burst_upload_kbps !== null)
            ? `${
                profile.burst_download_kbps !== null
                  ? formatRate(profile.burst_download_kbps)
                  : "—"
              } / ${
                profile.burst_upload_kbps !== null
                  ? formatRate(profile.burst_upload_kbps)
                  : "—"
              }`
            : "None";

        return (
          <article
            key={pkg.id}
            className="flex flex-col justify-between rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs transition-colors hover:border-border-strong"
          >
            <div>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <h3 className="truncate text-sm font-semibold text-ink-primary">
                    {pkg.name}
                  </h3>
                  <p className="mt-0.5 font-mono text-[11px] text-ink-muted">
                    {pkg.code} · v{pkg.version}
                  </p>
                </div>
                <StatusBadge
                  label={pkg.status}
                  tone={toneForStatus(pkg.status)}
                  dot
                />
              </div>

              {pkg.description && (
                <p className="mt-2 line-clamp-2 text-xs text-ink-secondary">
                  {pkg.description}
                </p>
              )}

              {/* Speed Hero & Verbatim Currency Price */}
              <div className="mt-4 flex items-baseline justify-between gap-2 rounded-lg border border-border-subtle bg-surface-subtle px-3.5 py-2.5">
                <div className="flex items-center gap-1.5">
                  <Gauge
                    className="h-4 w-4 text-brand-500"
                    aria-hidden="true"
                  />
                  <span className="text-lg font-bold tracking-tight text-ink-primary">
                    {speedHero}
                  </span>
                </div>
                <span className="text-sm font-semibold text-brand-600 dark:text-brand-500">
                  {pkg.currency_code} {pkg.price}
                </span>
              </div>

              {/* Authoritative Package Specs */}
              <dl className="mt-3.5 grid grid-cols-2 gap-x-3 gap-y-2 text-xs">
                <div>
                  <dt className="text-[11px] text-ink-muted">Upload</dt>
                  <dd className="font-medium text-ink-primary">{uploadRate}</dd>
                </div>
                <div>
                  <dt className="text-[11px] text-ink-muted">Burst (D / U)</dt>
                  <dd className="font-medium text-ink-primary">{burstText}</dd>
                </div>
                <div>
                  <dt className="text-[11px] text-ink-muted">Validity</dt>
                  <dd className="font-medium text-ink-primary">
                    {formatValidity(pkg.validity_minutes)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-ink-muted">Data Limit</dt>
                  <dd className="font-medium text-ink-primary">
                    {formatDataAllowance(pkg)}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-ink-muted">Package Type</dt>
                  <dd className="font-medium text-ink-primary">
                    {pkg.package_type}
                  </dd>
                </div>
                <div>
                  <dt className="text-[11px] text-ink-muted">Max Devices</dt>
                  <dd className="inline-flex items-center gap-1 font-medium text-ink-primary">
                    <Wifi className="h-3 w-3 text-ink-muted" aria-hidden="true" />
                    {pkg.concurrent_session_limit}
                  </dd>
                </div>
              </dl>
            </div>

            {canManage && (
              <div className="mt-4 flex flex-wrap items-center justify-end gap-1.5 border-t border-border-subtle pt-3">
                <button
                  type="button"
                  onClick={() => onEdit(pkg)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
                >
                  <Pencil className="h-3 w-3" aria-hidden="true" />
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => onCreateSnapshot(pkg)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
                >
                  <Camera className="h-3 w-3" aria-hidden="true" />
                  Snapshot
                </button>
                <button
                  type="button"
                  onClick={() => onToggleStatus(pkg)}
                  className="rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
                >
                  {pkg.status === "ACTIVE" ? "Archive" : "Activate"}
                </button>
              </div>
            )}
          </article>
        );
      })}
    </div>
  );
}
