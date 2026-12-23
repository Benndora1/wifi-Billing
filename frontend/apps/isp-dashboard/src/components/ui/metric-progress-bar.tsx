export type MetricProgressVariant =
  | "auto"
  | "brand"
  | "success"
  | "warning"
  | "danger"
  | "info";

export interface MetricProgressBarProps {
  label: string;
  value: number | null | undefined;
  max?: number;
  unit?: string;
  variant?: MetricProgressVariant;
  warningThresholdPct?: number;
  dangerThresholdPct?: number;
  showValue?: boolean;
  compact?: boolean;
  className?: string;
}

const FILL_CLASSES: Record<Exclude<MetricProgressVariant, "auto">, string> = {
  brand: "bg-brand-500",
  success: "bg-emerald-500",
  warning: "bg-amber-500",
  danger: "bg-rose-500",
  info: "bg-sky-500",
};

export function MetricProgressBar({
  label,
  value,
  max = 100,
  unit = "%",
  variant = "auto",
  warningThresholdPct = 70,
  dangerThresholdPct = 85,
  showValue = true,
  compact = false,
  className = "",
}: MetricProgressBarProps) {
  const safeMax = Number.isFinite(max) && max > 0 ? max : 100;
  const isMissing = value === null || value === undefined || !Number.isFinite(value);
  const clampedValue = isMissing ? 0 : Math.min(safeMax, Math.max(0, value));
  const pct = isMissing ? 0 : Math.round((clampedValue / safeMax) * 100);

  let resolvedVariant: Exclude<MetricProgressVariant, "auto">;
  if (variant === "auto") {
    if (isMissing) {
      resolvedVariant = "info";
    } else if (pct >= dangerThresholdPct) {
      resolvedVariant = "danger";
    } else if (pct >= warningThresholdPct) {
      resolvedVariant = "warning";
    } else {
      resolvedVariant = "success";
    }
  } else {
    resolvedVariant = variant;
  }

  const displayText = isMissing
    ? "N/A"
    : unit === "%"
      ? `${pct}%`
      : `${clampedValue}${unit}`;

  return (
    <div className={`w-full ${className}`}>
      <div
        className={`flex items-center justify-between gap-2 ${
          compact ? "text-[11px]" : "text-xs"
        }`}
      >
        <span className="truncate font-medium text-ink-secondary">{label}</span>
        {showValue && (
          <span className="shrink-0 font-semibold tabular-nums text-ink-primary">
            {displayText}
          </span>
        )}
      </div>

      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={safeMax}
        aria-valuenow={isMissing ? undefined : clampedValue}
        aria-valuetext={isMissing ? "No data available" : displayText}
        className={`mt-1.5 w-full overflow-hidden rounded-full bg-surface-subtle ${
          compact ? "h-1.5" : "h-2"
        }`}
      >
        {!isMissing && (
          <div
            style={{ width: `${pct}%` }}
            className={`h-full rounded-full transition-[width] duration-300 ${FILL_CLASSES[resolvedVariant]}`}
          />
        )}
      </div>
    </div>
  );
}
