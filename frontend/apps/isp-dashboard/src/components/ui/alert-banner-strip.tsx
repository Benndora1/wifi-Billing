"use client";

import { AlertOctagon, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";
import type { ReactNode } from "react";

export type AlertBannerVariant = "info" | "warning" | "critical" | "success";

export interface AlertBannerStripProps {
  variant: AlertBannerVariant;
  title: string;
  description?: string;
  action?: ReactNode;
  onDismiss?: () => void;
  dismissLabel?: string;
  className?: string;
}

const VARIANT_CONFIG: Record<
  AlertBannerVariant,
  {
    container: string;
    icon: typeof Info;
    role: "alert" | "status";
  }
> = {
  info: {
    container:
      "border-[var(--wf-status-info-border)] bg-[var(--wf-status-info-bg)] text-[var(--wf-status-info-fg)]",
    icon: Info,
    role: "status",
  },
  warning: {
    container:
      "border-[var(--wf-status-warning-border)] bg-[var(--wf-status-warning-bg)] text-[var(--wf-status-warning-fg)]",
    icon: AlertTriangle,
    role: "alert",
  },
  critical: {
    container:
      "border-[var(--wf-status-danger-border)] bg-[var(--wf-status-danger-bg)] text-[var(--wf-status-danger-fg)]",
    icon: AlertOctagon,
    role: "alert",
  },
  success: {
    container:
      "border-[var(--wf-status-success-border)] bg-[var(--wf-status-success-bg)] text-[var(--wf-status-success-fg)]",
    icon: CheckCircle2,
    role: "status",
  },
};

export function AlertBannerStrip({
  variant,
  title,
  description,
  action,
  onDismiss,
  dismissLabel = "Dismiss alert",
  className = "",
}: AlertBannerStripProps) {
  const config = VARIANT_CONFIG[variant];
  const Icon = config.icon;

  return (
    <div
      role={config.role}
      className={`flex flex-wrap items-start justify-between gap-3 rounded-xl border px-4 py-3 text-sm ${config.container} ${className}`}
    >
      <div className="flex min-w-0 flex-1 items-start gap-2.5">
        <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0">
          <p className="font-semibold">{title}</p>
          {description && <p className="mt-0.5 text-xs opacity-90">{description}</p>}
        </div>
      </div>

      {(action || onDismiss) && (
        <div className="flex shrink-0 items-center gap-2">
          {action}
          {onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              aria-label={dismissLabel}
              className="rounded-lg p-1 opacity-80 transition-opacity hover:opacity-100"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
      )}
    </div>
  );
}
