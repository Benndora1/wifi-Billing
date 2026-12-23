"use client";

import type { MonitoredRouterItem, RouterRecord } from "@wiflow/types";
import { Activity, ChevronLeft, ChevronRight, KeyRound, Radio, Server } from "lucide-react";

import {
  CardSkeleton,
  EmptyState,
  MetricProgressBar,
  StatusBadge,
  toneForStatus,
  type DataTablePagination,
} from "@/components/ui";

function formatUptime(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return "—";
  }
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m`;
}

export interface MonitoredRouterCardGridProps {
  routers: MonitoredRouterItem[];
  loading: boolean;
  pagination?: DataTablePagination;
  onInspect: (router: MonitoredRouterItem) => void;
}

export function MonitoredRouterCardGrid({
  routers,
  loading,
  pagination,
  onInspect,
}: MonitoredRouterCardGridProps) {
  if (loading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading router cards"
        className="grid gap-4 md:grid-cols-2"
      >
        {Array.from({ length: 4 }).map((_, idx) => (
          <CardSkeleton key={idx} />
        ))}
      </div>
    );
  }

  if (routers.length === 0) {
    return (
      <EmptyState
        icon={<Server className="h-5 w-5" aria-hidden="true" />}
        title="No routers found"
        description="Register a MikroTik RouterOS device or adjust your current filters."
      />
    );
  }

  const totalPages = pagination
    ? Math.max(1, Math.ceil(pagination.totalItems / pagination.pageSize))
    : 1;

  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
      {routers.map((router) => (
        <article
          key={router.router_id}
          className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs transition-colors hover:border-border-strong"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <Server
                  className="h-4 w-4 shrink-0 text-brand-500"
                  aria-hidden="true"
                />
                <h3 className="truncate text-sm font-semibold text-ink-primary">
                  {router.name}
                </h3>
              </div>
              <p className="mt-1 font-mono text-xs text-ink-muted">
                {router.vendor} · {router.nas_identifier}
                {router.site_name ? ` · ${router.site_name}` : ""}
              </p>
            </div>
            <StatusBadge
              label={router.status}
              tone={toneForStatus(router.status)}
              dot
            />
          </div>

          {/* Authoritative CPU & Memory Telemetry (null renders as N/A, never 0%) */}
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            <MetricProgressBar
              label="CPU Load"
              value={router.latest_cpu_load_pct}
              compact
            />
            <MetricProgressBar
              label="Memory Used"
              value={router.latest_memory_used_pct}
              compact
            />
          </div>

          <dl className="mt-4 grid grid-cols-3 gap-2 rounded-lg border border-border-subtle bg-surface-subtle p-3 text-xs">
            <div>
              <dt className="text-[11px] text-ink-muted">Sessions</dt>
              <dd className="mt-0.5 font-semibold text-ink-primary">
                {router.active_sessions}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-ink-muted">Latency</dt>
              <dd className="mt-0.5 font-semibold text-ink-primary">
                {router.latest_latency_ms !== null &&
                router.latest_latency_ms !== undefined
                  ? `${router.latest_latency_ms} ms`
                  : "—"}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-ink-muted">Uptime</dt>
              <dd className="mt-0.5 font-semibold text-ink-primary">
                {formatUptime(router.latest_uptime_seconds)}
              </dd>
            </div>
          </dl>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-border-subtle pt-3 text-xs">
            <span className="text-[11px] text-ink-muted">
              {router.last_seen_at
                ? `Last seen ${new Date(router.last_seen_at).toLocaleString()}`
                : "Never seen"}
            </span>
            <button
              type="button"
              onClick={() => onInspect(router)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
            >
              <Activity className="h-3.5 w-3.5" aria-hidden="true" />
              Diagnostics
            </button>
          </div>
        </article>
      ))}
      </div>

      {pagination && pagination.totalItems > pagination.pageSize && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border-subtle bg-surface-card px-4 py-3 text-xs text-ink-secondary">
          <p>
            Page{" "}
            <span className="font-semibold text-ink-primary">{pagination.page}</span> of{" "}
            <span className="font-semibold text-ink-primary">{totalPages}</span> (
            {pagination.totalItems} total)
          </p>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={pagination.page <= 1}
              onClick={() => pagination.onPageChange(pagination.page - 1)}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1.5 font-medium text-ink-secondary hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Previous
            </button>
            <button
              type="button"
              disabled={pagination.page >= totalPages}
              onClick={() => pagination.onPageChange(pagination.page + 1)}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1.5 font-medium text-ink-secondary hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export interface InventoryRouterCardGridProps {
  routers: RouterRecord[];
  loading: boolean;
  pagination?: DataTablePagination;
  onInspect: (router: RouterRecord) => void;
}

export function InventoryRouterCardGrid({
  routers,
  loading,
  pagination,
  onInspect,
}: InventoryRouterCardGridProps) {
  if (loading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading router cards"
        className="grid gap-4 md:grid-cols-2"
      >
        {Array.from({ length: 4 }).map((_, idx) => (
          <CardSkeleton key={idx} />
        ))}
      </div>
    );
  }

  if (routers.length === 0) {
    return (
      <EmptyState
        icon={<Radio className="h-5 w-5" aria-hidden="true" />}
        title="No routers registered"
        description="Register a MikroTik RouterOS device to manage NAS sync and health checks."
      />
    );
  }

  const totalPages = pagination
    ? Math.max(1, Math.ceil(pagination.totalItems / pagination.pageSize))
    : 1;

  return (
    <div className="space-y-4">
      <div className="grid gap-4 md:grid-cols-2">
      {routers.map((router) => (
        <article
          key={router.id}
          className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs transition-colors hover:border-border-strong"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h3 className="truncate text-sm font-semibold text-ink-primary">
                {router.name}
              </h3>
              <p className="mt-1 font-mono text-xs text-ink-muted">
                {router.vendor}
                {router.model ? ` · ${router.model}` : ""} · {router.management_host}:
                {router.management_port}
              </p>
            </div>
            <StatusBadge
              label={router.status}
              tone={toneForStatus(router.status)}
              dot
            />
          </div>

          <dl className="mt-4 grid grid-cols-2 gap-2 rounded-lg border border-border-subtle bg-surface-subtle p-3 text-xs">
            <div>
              <dt className="text-[11px] text-ink-muted">NAS Identifier</dt>
              <dd className="mt-0.5 font-mono text-ink-primary">
                {router.nas_identifier}
              </dd>
            </div>
            <div>
              <dt className="text-[11px] text-ink-muted">RouterOS</dt>
              <dd className="mt-0.5 text-ink-primary">
                {router.routeros_version || "—"}
              </dd>
            </div>
          </dl>

          <div className="mt-4 flex items-center justify-between gap-2 border-t border-border-subtle pt-3 text-xs">
            <span className="text-[11px] text-ink-muted">
              {router.last_seen_at
                ? `Last seen ${new Date(router.last_seen_at).toLocaleString()}`
                : "Telemetry requires ops.read"}
            </span>
            <button
              type="button"
              onClick={() => onInspect(router)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
            >
              <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
              Diagnostics
            </button>
          </div>
        </article>
      ))}
      </div>

      {pagination && pagination.totalItems > pagination.pageSize && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border-subtle bg-surface-card px-4 py-3 text-xs text-ink-secondary">
          <p>
            Page{" "}
            <span className="font-semibold text-ink-primary">{pagination.page}</span> of{" "}
            <span className="font-semibold text-ink-primary">{totalPages}</span> (
            {pagination.totalItems} total)
          </p>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={pagination.page <= 1}
              onClick={() => pagination.onPageChange(pagination.page - 1)}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1.5 font-medium text-ink-secondary hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
              Previous
            </button>
            <button
              type="button"
              disabled={pagination.page >= totalPages}
              onClick={() => pagination.onPageChange(pagination.page + 1)}
              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1.5 font-medium text-ink-secondary hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50"
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
