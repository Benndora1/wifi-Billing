import type { ReactNode } from "react";

export type BadgeTone = "success" | "warning" | "danger" | "info" | "neutral";

const TONE_STYLES: Record<BadgeTone, string> = {
  success: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
  warning: "bg-amber-50 text-amber-800 ring-amber-600/20",
  danger: "bg-rose-50 text-rose-700 ring-rose-600/20",
  info: "bg-sky-50 text-sky-700 ring-sky-600/20",
  neutral: "bg-slate-100 text-slate-700 ring-slate-500/20",
};

const DOT_STYLES: Record<BadgeTone, string> = {
  success: "bg-emerald-500",
  warning: "bg-amber-500",
  danger: "bg-rose-500",
  info: "bg-sky-500",
  neutral: "bg-slate-400",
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
  if (["ACTIVE", "ONLINE", "OK", "HEALTHY", "COMPLETED", "SENT", "RESOLVED", "CLOSED"].includes(normalized)) {
    return "success";
  }
  if (["TRIAL", "PENDING", "DEGRADED", "MAINTENANCE", "PAST_DUE", "INVESTIGATING", "ACKNOWLEDGED"].includes(normalized)) {
    return "warning";
  }
  if (["SUSPENDED", "OFFLINE", "FAILED", "DEAD_LETTER", "CRITICAL", "EXPIRED", "CANCELLED", "REVOKED"].includes(normalized)) {
    return "danger";
  }
  if (["OPEN", "INFO"].includes(normalized)) {
    return "info";
  }
  return "neutral";
}
