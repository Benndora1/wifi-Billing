import type { ReactNode } from "react";

export type BadgeTone = "success" | "warning" | "danger" | "info" | "neutral";

const TONE_STYLES: Record<BadgeTone, string> = {
  success:
    "bg-[var(--wf-status-success-bg)] text-[var(--wf-status-success-fg)] ring-[var(--wf-status-success-border)]",
  warning:
    "bg-[var(--wf-status-warning-bg)] text-[var(--wf-status-warning-fg)] ring-[var(--wf-status-warning-border)]",
  danger:
    "bg-[var(--wf-status-danger-bg)] text-[var(--wf-status-danger-fg)] ring-[var(--wf-status-danger-border)]",
  info: "bg-[var(--wf-status-info-bg)] text-[var(--wf-status-info-fg)] ring-[var(--wf-status-info-border)]",
  neutral:
    "bg-[var(--wf-status-neutral-bg)] text-[var(--wf-status-neutral-fg)] ring-[var(--wf-status-neutral-border)]",
};

const DOT_STYLES: Record<BadgeTone, string> = {
  success: "bg-[var(--wf-status-success-dot)]",
  warning: "bg-[var(--wf-status-warning-dot)]",
  danger: "bg-[var(--wf-status-danger-dot)]",
  info: "bg-[var(--wf-status-info-dot)]",
  neutral: "bg-[var(--wf-status-neutral-dot)]",
};

export interface StatusBadgeProps {
  label: string;
  tone?: BadgeTone;
  dot?: boolean;
  icon?: ReactNode;
  className?: string;
}

export function StatusBadge({
  label,
  tone = "neutral",
  dot = false,
  icon,
  className = "",
}: StatusBadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${TONE_STYLES[tone]} ${className}`}
    >
      {dot && (
        <span
          aria-hidden="true"
          className={`h-1.5 w-1.5 rounded-full ${DOT_STYLES[tone]}`}
        />
      )}
      {icon}
      {label}
    </span>
  );
}

export function toneForStatus(status: string | null | undefined): BadgeTone {
  const normalized = (status || "").toUpperCase();
  if (
    ["ACTIVE", "ONLINE", "OK", "HEALTHY", "COMPLETED", "SENT", "RESOLVED", "CLOSED"].includes(
      normalized
    )
  ) {
    return "success";
  }
  if (
    [
      "TRIAL",
      "PENDING",
      "DEGRADED",
      "MAINTENANCE",
      "PAST_DUE",
      "INVESTIGATING",
      "ACKNOWLEDGED",
    ].includes(normalized)
  ) {
    return "warning";
  }
  if (
    [
      "SUSPENDED",
      "OFFLINE",
      "FAILED",
      "DEAD_LETTER",
      "CRITICAL",
      "EXPIRED",
      "CANCELLED",
      "REVOKED",
    ].includes(normalized)
  ) {
    return "danger";
  }
  if (["OPEN", "INFO"].includes(normalized)) {
    return "info";
  }
  return "neutral";
}
