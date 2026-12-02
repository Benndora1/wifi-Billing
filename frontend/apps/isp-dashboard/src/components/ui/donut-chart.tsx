import { useId } from "react";

import { Skeleton } from "./skeleton";

export interface DonutChartSegment {
  key: string;
  label: string;
  value: number;
  /** CSS color string (hex, rgb, or CSS custom property). */
  color: string;
}

export interface DonutChartProps {
  title: string;
  subtitle?: string;
  segments: DonutChartSegment[];
  centerLabel?: string;
  centerValue?: string | number;
  loading?: boolean;
  emptyMessage?: string;
  className?: string;
}

export function DonutChart({
  title,
  subtitle,
  segments,
  centerLabel = "Total",
  centerValue,
  loading = false,
  emptyMessage = "No category data available.",
  className = "",
}: DonutChartProps) {
  const uid = useId();

  if (loading) {
    return (
      <div
        aria-busy="true"
        aria-label={`Loading ${title}`}
        className={`rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs ${className}`}
      >
        <Skeleton className="h-4 w-36" />
        <div className="mt-5 flex items-center gap-6">
          <Skeleton className="h-32 w-32 shrink-0 rounded-full" />
          <div className="flex-1 space-y-2.5">
            <Skeleton className="h-3.5 w-full" />
            <Skeleton className="h-3.5 w-4/5" />
            <Skeleton className="h-3.5 w-3/4" />
          </div>
        </div>
      </div>
    );
  }

  const normalized = segments.map((s) => ({
    ...s,
    value: Number.isFinite(s.value) ? Math.max(0, s.value) : 0,
  }));
  const total = normalized.reduce((sum, seg) => sum + seg.value, 0);

  const radius = 52;
  const strokeWidth = 16;
  const size = 140;
  const center = size / 2;
  const circumference = 2 * Math.PI * radius;

  const arcSegments = normalized.reduce<
    { segment: (typeof normalized)[number]; dashLength: number; dashOffset: number }[]
  >((acc, seg) => {
    const prevOffset =
      acc.length > 0
        ? acc[acc.length - 1].dashOffset - acc[acc.length - 1].dashLength
        : 0;
    const dashLength = total > 0 ? (seg.value / total) * circumference : 0;
    acc.push({
      segment: seg,
      dashLength,
      dashOffset: prevOffset,
    });
    return acc;
  }, []);

  const descriptionText =
    total === 0
      ? emptyMessage
      : `${title}: ${normalized
          .map((s) => {
            const pct = Math.round((s.value / total) * 100);
            return `${s.label} ${s.value} (${pct}%)`;
          })
          .join(", ")}. Total ${total}.`;

  return (
    <div
      className={`rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs ${className}`}
    >
      <div>
        <h3 className="text-sm font-semibold text-ink-primary">{title}</h3>
        {subtitle && <p className="mt-0.5 text-xs text-ink-muted">{subtitle}</p>}
      </div>

      {total === 0 ? (
        <div className="mt-4 flex h-36 items-center justify-center rounded-lg border border-dashed border-border-subtle bg-surface-subtle px-4 text-center text-xs text-ink-muted">
          {emptyMessage}
        </div>
      ) : (
        <div className="mt-4 flex flex-col items-center gap-5 sm:flex-row sm:items-center">
          <div className="relative h-36 w-36 shrink-0">
            <svg
              role="img"
              aria-labelledby={`donut-title-${uid} donut-desc-${uid}`}
              viewBox={`0 0 ${size} ${size}`}
              className="h-full w-full -rotate-90"
            >
              <title id={`donut-title-${uid}`}>{title}</title>
              <desc id={`donut-desc-${uid}`}>{descriptionText}</desc>
              <circle
                cx={center}
                cy={center}
                r={radius}
                fill="none"
                stroke="var(--wf-surface-subtle)"
                strokeWidth={strokeWidth}
              />
              {arcSegments
                .filter((item) => item.segment.value > 0)
                .map(({ segment, dashLength, dashOffset }) => (
                  <circle
                    key={segment.key}
                    cx={center}
                    cy={center}
                    r={radius}
                    fill="none"
                    stroke={segment.color}
                    strokeWidth={strokeWidth}
                    strokeDasharray={`${dashLength} ${circumference - dashLength}`}
                    strokeDashoffset={dashOffset}
                  />
                ))}
            </svg>
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
              <span className="text-lg font-semibold leading-tight text-ink-primary">
                {centerValue ?? total.toLocaleString()}
              </span>
              <span className="text-[11px] font-medium text-ink-muted">
                {centerLabel}
              </span>
            </div>
          </div>

          <dl className="w-full flex-1 space-y-2.5 text-xs">
            {normalized.map((seg) => {
              const pct = Math.round((seg.value / total) * 100);
              return (
                <div
                  key={seg.key}
                  className="flex items-center justify-between gap-3"
                >
                  <dt className="flex min-w-0 items-center gap-2 text-ink-secondary">
                    <span
                      aria-hidden="true"
                      className="h-2.5 w-2.5 shrink-0 rounded-full"
                      style={{ backgroundColor: seg.color }}
                    />
                    <span className="truncate">{seg.label}</span>
                  </dt>
                  <dd className="shrink-0 font-semibold text-ink-primary">
                    {seg.value.toLocaleString()}{" "}
                    <span className="font-normal text-ink-muted">({pct}%)</span>
                  </dd>
                </div>
              );
            })}
          </dl>
        </div>
      )}
    </div>
  );
}
