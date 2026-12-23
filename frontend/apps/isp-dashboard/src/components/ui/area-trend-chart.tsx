"use client";

import { useId, useState } from "react";

import { Skeleton } from "./skeleton";

export interface AreaTrendPoint {
  label: string;
  value: number;
  secondaryValue?: number;
}

export interface AreaTrendChartProps {
  title: string;
  subtitle?: string;
  points: AreaTrendPoint[];
  primaryLabel?: string;
  secondaryLabel?: string;
  formatValue?: (value: number) => string;
  loading?: boolean;
  emptyMessage?: string;
  height?: number;
  className?: string;
}

const DEFAULT_FORMAT = (v: number) =>
  Number.isFinite(v) ? v.toLocaleString() : "0";

export function AreaTrendChart({
  title,
  subtitle,
  points,
  primaryLabel = "Primary",
  secondaryLabel,
  formatValue = DEFAULT_FORMAT,
  loading = false,
  emptyMessage = "No trend data available for this period.",
  height = 220,
  className = "",
}: AreaTrendChartProps) {
  const uid = useId();
  const [activeIndex, setActiveIndex] = useState<number | null>(null);

  const safePoints = points.map((p) => ({
    label: p.label,
    value: Number.isFinite(p.value) ? Math.max(0, p.value) : 0,
    secondaryValue:
      typeof p.secondaryValue === "number" && Number.isFinite(p.secondaryValue)
        ? Math.max(0, p.secondaryValue)
        : undefined,
  }));

  const hasSecondary = Boolean(
    secondaryLabel && safePoints.some((p) => p.secondaryValue !== undefined)
  );

  if (loading) {
    return (
      <div
        aria-busy="true"
        aria-label={`Loading ${title}`}
        className={`rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs ${className}`}
      >
        <Skeleton className="h-4 w-40" />
        <Skeleton className="mt-2 h-3 w-56" />
        <Skeleton className="mt-5 h-44 w-full rounded-lg" />
      </div>
    );
  }

  const width = 640;
  const padLeft = 56;
  const padRight = 16;
  const padTop = 16;
  const padBottom = 32;
  const innerW = width - padLeft - padRight;
  const innerH = height - padTop - padBottom;

  const allValues = safePoints.flatMap((p) =>
    p.secondaryValue !== undefined ? [p.value, p.secondaryValue] : [p.value]
  );
  const primaryMax =
    safePoints.length > 0 ? Math.max(...safePoints.map((p) => p.value)) : 0;
  const rawMax = allValues.length > 0 ? Math.max(...allValues) : 0;
  const maxValue = rawMax > 0 ? rawMax * 1.1 : 1;

  const xFor = (idx: number) => {
    if (safePoints.length <= 1) return padLeft + innerW / 2;
    return padLeft + (idx / (safePoints.length - 1)) * innerW;
  };
  const yFor = (val: number) =>
    padTop + innerH - Math.min(1, Math.max(0, val / maxValue)) * innerH;

  const primaryCoords = safePoints.map((p, idx) => ({
    x: xFor(idx),
    y: yFor(p.value),
    point: p,
  }));

  const primaryLinePath = primaryCoords
    .map((c, idx) => `${idx === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
    .join(" ");

  const baselineY = padTop + innerH;
  const primaryAreaPath =
    primaryCoords.length > 0
      ? `${primaryLinePath} L ${primaryCoords[primaryCoords.length - 1].x.toFixed(1)} ${baselineY.toFixed(1)} L ${primaryCoords[0].x.toFixed(1)} ${baselineY.toFixed(1)} Z`
      : "";

  const secondaryCoords = hasSecondary
    ? safePoints.map((p, idx) => ({
        x: xFor(idx),
        y: yFor(p.secondaryValue ?? 0),
        point: p,
      }))
    : [];

  const secondaryLinePath = secondaryCoords
    .map((c, idx) => `${idx === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`)
    .join(" ");

  const yTicks = [0, 0.5, 1].map((ratio) => ({
    y: padTop + innerH * (1 - ratio),
    value: maxValue * ratio,
  }));

  const inspected =
    activeIndex !== null && activeIndex >= 0 && activeIndex < safePoints.length
      ? safePoints[activeIndex]
      : null;

  const summaryText =
    safePoints.length === 0
      ? emptyMessage
      : `${title} across ${safePoints.length} intervals from ${safePoints[0].label} to ${safePoints[safePoints.length - 1].label}. Peak ${primaryLabel}: ${formatValue(primaryMax)}.`;

  return (
    <div
      className={`rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs ${className}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-ink-primary">{title}</h3>
          {subtitle && <p className="mt-0.5 text-xs text-ink-muted">{subtitle}</p>}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-ink-secondary">
          <span className="inline-flex items-center gap-1.5">
            <span
              aria-hidden="true"
              className="h-2.5 w-2.5 rounded-full bg-brand-500"
            />
            {primaryLabel}
          </span>
          {hasSecondary && secondaryLabel && (
            <span className="inline-flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className="h-2.5 w-2.5 rounded-full bg-emerald-500"
              />
              {secondaryLabel}
            </span>
          )}
        </div>
      </div>

      {safePoints.length === 0 ? (
        <div className="mt-4 flex h-40 items-center justify-center rounded-lg border border-dashed border-border-subtle bg-surface-subtle px-4 text-center text-xs text-ink-muted">
          {emptyMessage}
        </div>
      ) : (
        <div className="mt-4">
          <div className="mb-2 min-h-[20px] text-xs text-ink-secondary" aria-live="polite">
            {inspected ? (
              <span>
                <strong className="font-semibold text-ink-primary">
                  {inspected.label}:
                </strong>{" "}
                {primaryLabel} {formatValue(inspected.value)}
                {hasSecondary &&
                  secondaryLabel &&
                  inspected.secondaryValue !== undefined && (
                    <>
                      {" "}
                      · {secondaryLabel} {formatValue(inspected.secondaryValue)}
                    </>
                  )}
              </span>
            ) : (
              <span className="text-ink-muted">
                Focus or hover a data point to inspect values.
              </span>
            )}
          </div>

          <div className="w-full overflow-x-auto">
            <svg
              role="img"
              aria-labelledby={`chart-title-${uid} chart-desc-${uid}`}
              viewBox={`0 0 ${width} ${height}`}
              className="h-auto w-full min-w-[320px]"
            >
              <title id={`chart-title-${uid}`}>{title}</title>
              <desc id={`chart-desc-${uid}`}>{summaryText}</desc>

              <defs>
                <linearGradient id={`area-grad-${uid}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#0ea5e9" stopOpacity="0.28" />
                  <stop offset="100%" stopColor="#0ea5e9" stopOpacity="0.02" />
                </linearGradient>
              </defs>

              {/* Horizontal gridlines & Y ticks */}
              {yTicks.map((tick, idx) => (
                <g key={idx}>
                  <line
                    x1={padLeft}
                    x2={width - padRight}
                    y1={tick.y}
                    y2={tick.y}
                    stroke="var(--wf-border-subtle)"
                    strokeDasharray={idx === 0 ? undefined : "3 3"}
                  />
                  <text
                    x={padLeft - 8}
                    y={tick.y + 4}
                    textAnchor="end"
                    fill="var(--wf-ink-muted)"
                    fontSize="11"
                  >
                    {formatValue(Math.round(tick.value))}
                  </text>
                </g>
              ))}

              {/* Area fill */}
              {primaryCoords.length > 1 && (
                <path d={primaryAreaPath} fill={`url(#area-grad-${uid})`} />
              )}

              {/* Primary line */}
              {primaryCoords.length > 1 && (
                <path
                  d={primaryLinePath}
                  fill="none"
                  stroke="#0ea5e9"
                  strokeWidth="2.25"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              )}

              {/* Optional secondary line */}
              {secondaryCoords.length > 1 && (
                <path
                  d={secondaryLinePath}
                  fill="none"
                  stroke="#10b981"
                  strokeWidth="2"
                  strokeDasharray="4 3"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              )}

              {/* Interactive points */}
              {primaryCoords.map((coord, idx) => {
                const isActive = activeIndex === idx;
                const showLabel =
                  safePoints.length <= 7 ||
                  idx === 0 ||
                  idx === safePoints.length - 1 ||
                  idx % Math.ceil(safePoints.length / 6) === 0;
                return (
                  <g key={`${coord.point.label}-${idx}`}>
                    {showLabel && (
                      <text
                        x={coord.x}
                        y={height - 8}
                        textAnchor="middle"
                        fill="var(--wf-ink-muted)"
                        fontSize="11"
                      >
                        {coord.point.label}
                      </text>
                    )}
                    <circle
                      cx={coord.x}
                      cy={coord.y}
                      r={isActive ? 5 : 3.5}
                      fill={isActive ? "#0284c7" : "#0ea5e9"}
                      stroke="var(--wf-surface-card)"
                      strokeWidth="1.75"
                      tabIndex={0}
                      role="button"
                      aria-label={
                        hasSecondary &&
                        secondaryLabel &&
                        coord.point.secondaryValue !== undefined
                          ? `${coord.point.label}: ${primaryLabel} ${formatValue(coord.point.value)}, ${secondaryLabel} ${formatValue(coord.point.secondaryValue)}`
                          : `${coord.point.label}: ${primaryLabel} ${formatValue(coord.point.value)}`
                      }
                      onMouseEnter={() => setActiveIndex(idx)}
                      onMouseLeave={() => setActiveIndex(null)}
                      onFocus={() => setActiveIndex(idx)}
                      onBlur={() => setActiveIndex(null)}
                      className="cursor-pointer focus-visible:outline-2"
                    />
                  </g>
                );
              })}
            </svg>
          </div>

          {/* Screen-reader data table */}
          <table className="sr-only">
            <caption>{title}</caption>
            <thead>
              <tr>
                <th scope="col">Interval</th>
                <th scope="col">{primaryLabel}</th>
                {hasSecondary && secondaryLabel && <th scope="col">{secondaryLabel}</th>}
              </tr>
            </thead>
            <tbody>
              {safePoints.map((p, idx) => (
                <tr key={`${p.label}-${idx}`}>
                  <td>{p.label}</td>
                  <td>{formatValue(p.value)}</td>
                  {hasSecondary && (
                    <td>{formatValue(p.secondaryValue ?? 0)}</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
