"use client";

import { AlertCircle, RefreshCw, ShieldAlert } from "lucide-react";

export interface ErrorBannerProps {
  message: string;
  title?: string;
  onRetry?: () => void;
  className?: string;
}

export function ErrorBanner({
  message,
  title = "Something went wrong",
  onRetry,
  className = "",
}: ErrorBannerProps) {
  return (
    <div
      role="alert"
      className={`flex flex-wrap items-start justify-between gap-3 rounded-xl border border-[var(--wf-status-danger-border)] bg-[var(--wf-status-danger-bg)] px-4 py-3 text-sm text-[var(--wf-status-danger-fg)] ${className}`}
    >
      <div className="flex items-start gap-2.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <div>
          <p className="font-semibold">{title}</p>
          <p className="mt-0.5 opacity-90">{message}</p>
        </div>
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--wf-status-danger-border)] bg-surface-card px-3 py-1.5 text-xs font-medium text-[var(--wf-status-danger-fg)] hover:bg-surface-hover"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          Retry
        </button>
      )}
    </div>
  );
}

export function ForbiddenState({
  title = "Access restricted",
  description = "Your current tenant role does not include permission to view this section. Contact your ISP administrator if you need access.",
}: {
  title?: string;
  description?: string;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center rounded-xl border border-[var(--wf-status-warning-border)] bg-[var(--wf-status-warning-bg)] px-6 py-12 text-center"
    >
      <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-[var(--wf-status-warning-border)] text-[var(--wf-status-warning-fg)]">
        <ShieldAlert className="h-5 w-5" aria-hidden="true" />
      </div>
      <h2 className="text-base font-semibold text-ink-primary">{title}</h2>
      <p className="mt-1 max-w-md text-sm text-ink-secondary">{description}</p>
    </div>
  );
}
