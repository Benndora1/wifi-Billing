import type { ReactNode } from "react";

import { CardSkeleton } from "./skeleton";
import { StatusBadge, type BadgeTone } from "./status-badge";

export interface KpiCardProps {
  title: string;
  value: string | number;
  subtitle?: string;
  icon?: ReactNode;
  badge?: { label: string; tone?: BadgeTone };
  loading?: boolean;
}

export function KpiCard({
  title,
  value,
  subtitle,
  icon,
  badge,
  loading = false,
}: KpiCardProps) {
  if (loading) {
    return <CardSkeleton />;
  }

  return (
    <div className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs transition-colors hover:border-border-strong">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-medium uppercase tracking-wide text-ink-muted">
          {title}
        </p>
        {icon && (
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-surface-subtle text-ink-secondary ring-1 ring-border-subtle">
            {icon}
          </div>
        )}
      </div>

      <div className="mt-2 flex items-baseline gap-2.5">
        <p className="text-2xl font-semibold tracking-tight text-ink-primary">
          {value}
        </p>
        {badge && <StatusBadge label={badge.label} tone={badge.tone} />}
      </div>

      {subtitle && <p className="mt-1.5 text-xs text-ink-muted">{subtitle}</p>}
    </div>
  );
}
