"use client";

import type {
  MonitoredRouterItem,
  NetworkFleetSummary,
  OperationalIncident,
} from "@wiflow/types";
import { ArrowRight, Check, Globe, MapPin, Router } from "lucide-react";
import Link from "next/link";

import {
  AlertBannerStrip,
  EmptyState,
  StatusBadge,
  toneForStatus,
} from "@/components/ui";

export interface NocOverviewPanelProps {
  fleetSummary: NetworkFleetSummary | null;
  monitoredRouters: MonitoredRouterItem[];
  openIncidents: OperationalIncident[];
  canManageIncidents: boolean;
  acknowledgingId: string | null;
  onAcknowledgeIncident: (incidentId: string) => void;
  onInspectRouter: (router: MonitoredRouterItem) => void;
}

export function NocOverviewPanel({
  fleetSummary,
  monitoredRouters,
  openIncidents,
  canManageIncidents,
  acknowledgingId,
  onAcknowledgeIncident,
  onInspectRouter,
}: NocOverviewPanelProps) {
  const sites = fleetSummary?.sites ?? [];

  return (
    <div className="space-y-4">
      {/* Active NOC Alerts / Incidents Strip */}
      <section aria-label="Active network alerts" className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-ink-primary">
            Active NOC Alerts ({openIncidents.length})
          </h2>
          <div className="flex items-center gap-3">
            {openIncidents.length > 0 && !canManageIncidents && (
              <span className="text-[11px] text-ink-muted">
                Read-only · ops.incidents.manage required to acknowledge
              </span>
            )}
            {openIncidents.length > 0 && (
              <Link
                href="/dashboard/incidents"
                className="inline-flex items-center gap-1 text-xs font-medium text-brand-600 hover:underline dark:text-brand-500"
              >
                View all
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            )}
          </div>
        </div>

        {openIncidents.length === 0 ? (
          <AlertBannerStrip
            variant="success"
            title="No open NOC incidents"
            description="All monitored routers and subsystems are currently free of open incident alerts."
          />
        ) : (
          <div className="space-y-2">
            {openIncidents.slice(0, 5).map((inc) => {
              const variant =
                inc.severity === "CRITICAL"
                  ? "critical"
                  : inc.severity === "HIGH" || inc.severity === "MEDIUM"
                    ? "warning"
                    : "info";
              const isAcking = acknowledgingId === inc.id;
              return (
                <AlertBannerStrip
                  key={inc.id}
                  variant={variant}
                  title={`[${inc.severity}] ${inc.title}`}
                  description={`${inc.source_subsystem} · Detected ${new Date(
                    inc.first_detected_at
                  ).toLocaleString()}${inc.summary ? ` · ${inc.summary}` : ""}`}
                  action={
                    canManageIncidents ? (
                      <button
                        type="button"
                        disabled={isAcking}
                        onClick={() => onAcknowledgeIncident(inc.id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover disabled:opacity-50"
                      >
                        <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        {isAcking ? "Acknowledging..." : "Acknowledge"}
                      </button>
                    ) : undefined
                  }
                />
              );
            })}
          </div>
        )}
      </section>

      {/* Read-Only Site -> Router Topology Presentation */}
      {fleetSummary && (
        <section
          aria-label="Site to router topology"
          className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-ink-primary">
                Site → Router Topology
              </h2>
              <p className="mt-0.5 text-xs text-ink-muted">
                Read-only hierarchy from authoritative site and router health telemetry. Select a router node to inspect diagnostics.
              </p>
            </div>
            <StatusBadge
              label={`Fleet: ${fleetSummary.overall_status}`}
              tone={toneForStatus(fleetSummary.overall_status)}
              dot
            />
          </div>

          {sites.length === 0 && monitoredRouters.length === 0 ? (
            <EmptyState
              className="mt-4 py-6"
              icon={<Globe className="h-4 w-4" aria-hidden="true" />}
              title="No topology nodes available"
              description="Register a network site and router to visualize your fleet topology."
            />
          ) : (
            <div className="mt-4 space-y-3">
              {/* Root Core Node */}
              <div className="inline-flex items-center gap-2 rounded-lg border border-brand-500/30 bg-[var(--wf-status-info-bg)] px-3 py-1.5 text-xs font-semibold text-[var(--wf-status-info-fg)]">
                <Globe className="h-3.5 w-3.5" aria-hidden="true" />
                WiFlow Core · {fleetSummary.online_routers}/{fleetSummary.total_routers} routers online
              </div>

              <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
                {sites.map((site) => {
                  const siteRouters = monitoredRouters.filter((r) =>
                    site.site_id ? r.site_id === site.site_id : !r.site_id
                  );
                  return (
                    <div
                      key={site.site_id || site.site_name}
                      className="rounded-lg border border-border-subtle bg-surface-subtle p-3.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-1.5">
                          <MapPin
                            className="h-3.5 w-3.5 shrink-0 text-brand-500"
                            aria-hidden="true"
                          />
                          <p className="truncate text-xs font-semibold text-ink-primary">
                            {site.site_name}
                          </p>
                        </div>
                        <span className="shrink-0 text-[11px] font-medium text-ink-muted">
                          {site.online}/{site.total_routers} up
                        </span>
                      </div>

                      {siteRouters.length > 0 ? (
                        <ul className="mt-2.5 space-y-1.5">
                          {siteRouters.map((router) => (
                            <li key={router.router_id}>
                              <button
                                type="button"
                                onClick={() => onInspectRouter(router)}
                                className="flex w-full items-center justify-between gap-2 rounded-md border border-border-subtle bg-surface-card px-2.5 py-1.5 text-left text-xs transition-colors hover:border-brand-500 hover:bg-surface-hover"
                              >
                                <span className="flex min-w-0 items-center gap-1.5 font-medium text-ink-primary">
                                  <Router
                                    className="h-3.5 w-3.5 shrink-0 text-ink-muted"
                                    aria-hidden="true"
                                  />
                                  <span className="truncate">{router.name}</span>
                                </span>
                                <StatusBadge
                                  label={router.status}
                                  tone={toneForStatus(router.status)}
                                  dot
                                />
                              </button>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <p className="mt-2 text-[11px] text-ink-muted">
                          {site.total_routers} router(s) in site summary
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
