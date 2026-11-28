"use client";

import { ChevronDown } from "lucide-react";
import { useId, useState } from "react";

import type { RevenueTrendPoint } from "@/lib/demo-analytics";
import type { DemoRouter } from "@/lib/demo-store";

interface RevenueTrendChartProps {
  points: RevenueTrendPoint[];
  timeframeLabel: string;
}

/**
 * Responsive zero-dependency SVG column chart distinguishing immutable
 * illustrative historical baselines from current-session live synthetic deltas.
 */
export function RevenueTrendChart({ points, timeframeLabel }: RevenueTrendChartProps) {
  const [focusedId, setFocusedId] = useState<string | null>(null);
  const [legendOpen, setLegendOpen] = useState(false);
  const legendId = useId();

  if (points.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-5 text-xs text-slate-600">
        No trend buckets available for the current filter.
      </div>
    );
  }

  const maxTotal = Math.max(100, ...points.map((p) => p.totalKes));
  const chartHeight = 156;
  const topPad = 14;
  const bottomPad = 28;
  const usableHeight = chartHeight - topPad - bottomPad;
  const viewWidth = 420;
  const colStep = viewWidth / points.length;
  const barWidth = Math.min(34, Math.max(18, colStep * 0.56));

  const activePoint =
    points.find((p) => p.id === focusedId) ?? points[points.length - 1];

  return (
    <div className="space-y-3">
      {/* Legend & Active Readout */}
      <div className="flex flex-col gap-2 text-[11px] min-[401px]:flex-row min-[401px]:flex-wrap min-[401px]:items-center min-[401px]:justify-between">
        <div className="flex flex-col gap-2 min-[401px]:flex-row min-[401px]:flex-wrap min-[401px]:items-center">
          <button
            type="button"
            aria-expanded={legendOpen}
            aria-controls={legendId}
            onClick={() => setLegendOpen((prev) => !prev)}
            className="inline-flex w-fit items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-1 min-[401px]:hidden"
          >
            <span>{legendOpen ? "Hide legend" : "Show legend"}</span>
            <ChevronDown
              className={`h-3.5 w-3.5 transition-transform ${legendOpen ? "rotate-180" : ""}`}
              aria-hidden="true"
            />
          </button>
          <div
            id={legendId}
            className={`${
              legendOpen ? "flex flex-col gap-1.5" : "hidden"
            } text-slate-600 min-[401px]:flex min-[401px]:flex-row min-[401px]:flex-wrap min-[401px]:items-center min-[401px]:gap-3`}
          >
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 shrink-0 rounded-xs bg-slate-400" aria-hidden="true" />
              Illustrative Historical Baseline
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 shrink-0 rounded-xs bg-sky-600" aria-hidden="true" />
              Current Period Baseline
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 shrink-0 rounded-xs bg-emerald-500" aria-hidden="true" />
              Live Session Delta
            </span>
          </div>
        </div>
        {activePoint && (
          <span className="break-words font-mono text-[11px] font-semibold text-slate-800">
            {activePoint.label}: KES {activePoint.totalKes.toLocaleString()}
            {activePoint.liveDeltaKes > 0
              ? ` (+KES ${activePoint.liveDeltaKes.toLocaleString()} live)`
              : ""}
          </span>
        )}
      </div>

      {/* Accessible SVG Column Chart */}
      <div className="w-full overflow-hidden rounded-xl border border-slate-100 bg-slate-50/70 p-3">
        <svg
          viewBox={`0 0 ${viewWidth} ${chartHeight}`}
          className="h-44 w-full"
          role="img"
          aria-label={`Illustrative ${timeframeLabel} synthetic revenue trend chart`}
        >
          <title>Illustrative {timeframeLabel} Synthetic Revenue Trend</title>
          <desc>
            Column chart comparing immutable illustrative historical revenue baselines with the
            current period and any live synthetic session revenue delta.
          </desc>

          {/* Subtle horizontal reference gridlines */}
          {[0.25, 0.5, 0.75, 1].map((ratio) => {
            const y = topPad + usableHeight * (1 - ratio);
            return (
              <line
                key={ratio}
                x1={6}
                x2={viewWidth - 6}
                y1={y}
                y2={y}
                stroke="#e2e8f0"
                strokeDasharray="3 3"
                strokeWidth={1}
              />
            );
          })}

          {points.map((pt, idx) => {
            const cx = colStep * idx + colStep / 2;
            const x = cx - barWidth / 2;
            const baseHeight = Math.max(2, (pt.baselineKes / maxTotal) * usableHeight);
            const deltaHeight =
              pt.liveDeltaKes > 0
                ? Math.max(3, (pt.liveDeltaKes / maxTotal) * usableHeight)
                : 0;
            const baseY = topPad + usableHeight - baseHeight;
            const deltaY = Math.max(topPad, baseY - deltaHeight);

            return (
              <g
                key={pt.id}
                onMouseEnter={() => setFocusedId(pt.id)}
              >
                <rect
                  x={x}
                  y={baseY}
                  width={barWidth}
                  height={baseHeight}
                  rx={4}
                  fill={pt.isCurrentPeriod ? "#0284c7" : "#94a3b8"}
                />
                {deltaHeight > 0 && (
                  <rect
                    x={x}
                    y={deltaY}
                    width={barWidth}
                    height={deltaHeight}
                    rx={3}
                    fill="#10b981"
                  />
                )}
                <text
                  x={cx}
                  y={chartHeight - 8}
                  textAnchor="middle"
                  className="fill-slate-600 text-[10px] font-medium"
                >
                  {pt.label}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Compact accessible tabular summary */}
      <div className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
        {points.slice(-4).map((pt) => (
          <div
            key={pt.id}
            className={`rounded-lg border px-2.5 py-1.5 ${
              pt.isCurrentPeriod
                ? "border-sky-200 bg-sky-50/60 text-sky-950"
                : "border-slate-100 bg-slate-50 text-slate-700"
            }`}
          >
            <p className="font-semibold">{pt.label}</p>
            <p className="tabular-nums font-mono text-slate-900">
              KES {pt.totalKes.toLocaleString()}
            </p>
          </div>
        ))}
      </div>
    </div>
  );
}

export interface HorizontalBarItem {
  label: string;
  valueLabel: string;
  subLabel?: string;
  value: number;
  sharePct: number;
  tone?: "sky" | "indigo" | "emerald";
}

interface HorizontalBreakdownListProps {
  items: HorizontalBarItem[];
  emptyText: string;
  ariaLabel: string;
}

const BAR_TONE_CLASSES: Record<NonNullable<HorizontalBarItem["tone"]>, string> = {
  sky: "bg-sky-600",
  indigo: "bg-indigo-600",
  emerald: "bg-emerald-600",
};

export function HorizontalBreakdownList({
  items,
  emptyText,
  ariaLabel,
}: HorizontalBreakdownListProps) {
  if (items.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
        {emptyText}
      </p>
    );
  }

  const maxValue = Math.max(1, ...items.map((i) => i.value));

  return (
    <ul aria-label={ariaLabel} className="space-y-3">
      {items.map((item) => {
        const widthPct = item.value > 0 ? Math.max(4, Math.round((item.value / maxValue) * 100)) : 0;
        const barTone = BAR_TONE_CLASSES[item.tone ?? "sky"];
        return (
          <li key={item.label} className="space-y-1 text-xs">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-semibold text-slate-800">{item.label}</span>
              <span className="tabular-nums font-medium text-slate-900">
                {item.valueLabel}{" "}
                <span className="text-[11px] font-normal text-slate-500">
                  ({item.sharePct}%)
                </span>
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
              <div
                className={`h-full rounded-full transition-all ${barTone}`}
                style={{ width: `${widthPct}%` }}
                aria-hidden="true"
              />
            </div>
            {item.subLabel && <p className="text-[11px] text-slate-500">{item.subLabel}</p>}
          </li>
        );
      })}
    </ul>
  );
}

export interface SegmentedBarSegment {
  label: string;
  count: number;
  colorClass: string;
  dotClass: string;
}

interface SegmentedProportionBarProps {
  segments: SegmentedBarSegment[];
  ariaLabel: string;
  emptyText: string;
}

export function SegmentedProportionBar({
  segments,
  ariaLabel,
  emptyText,
}: SegmentedProportionBarProps) {
  const total = segments.reduce((sum, s) => sum + s.count, 0);

  if (total === 0) {
    return (
      <p className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-500">
        {emptyText}
      </p>
    );
  }

  return (
    <div className="space-y-2.5">
      <div
        role="img"
        aria-label={`${ariaLabel}: ${segments.map((s) => `${s.label} ${s.count}`).join(", ")}`}
        className="flex h-3 w-full overflow-hidden rounded-full bg-slate-100"
      >
        {segments
          .filter((s) => s.count > 0)
          .map((seg) => {
            const pct = (seg.count / total) * 100;
            return (
              <div
                key={seg.label}
                className={`h-full ${seg.colorClass}`}
                style={{ width: `${pct}%` }}
              />
            );
          })}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1.5 text-xs">
        {segments.map((seg) => {
          const pct = Math.round((seg.count / total) * 100);
          return (
            <span key={seg.label} className="inline-flex items-center gap-1.5 text-slate-700">
              <span className={`h-2.5 w-2.5 rounded-full ${seg.dotClass}`} aria-hidden="true" />
              <span className="font-medium">{seg.label}:</span>
              <span className="tabular-nums font-semibold text-slate-900">{seg.count}</span>
              <span className="text-[11px] text-slate-500">({pct}%)</span>
            </span>
          );
        })}
      </div>
    </div>
  );
}

interface RouterMetricMetersProps {
  routers: DemoRouter[];
}

export function RouterMetricMeters({ routers }: RouterMetricMetersProps) {
  if (routers.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
        No routers present in the current synthetic snapshot.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      {routers.map((router) => (
        <article
          key={router.id}
          className="rounded-xl border border-slate-100 bg-slate-50 p-3.5 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="font-semibold text-slate-900">{router.name}</p>
              <p className="text-[11px] text-slate-500">
                {router.site} · <span className="font-mono">{router.nasIp}</span>
              </p>
            </div>
            <div className="flex items-center gap-2">
              <span className="tabular-nums font-semibold text-slate-800">
                {router.activeSessions} sessions
              </span>
              <span
                className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                  router.status === "ONLINE"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-amber-100 text-amber-800"
                }`}
              >
                {router.status}
              </span>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <div>
              <div className="flex justify-between text-[11px] text-slate-600">
                <span>CPU Snapshot</span>
                <span className="tabular-nums font-semibold text-slate-900">{router.cpuPct}%</span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className={`h-full rounded-full ${
                    router.cpuPct >= 80 ? "bg-amber-500" : "bg-sky-600"
                  }`}
                  style={{ width: `${Math.min(100, router.cpuPct)}%` }}
                  aria-hidden="true"
                />
              </div>
            </div>

            <div>
              <div className="flex justify-between text-[11px] text-slate-600">
                <span>Memory Snapshot</span>
                <span className="tabular-nums font-semibold text-slate-900">
                  {router.memoryPct}%
                </span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className={`h-full rounded-full ${
                    router.memoryPct >= 80 ? "bg-amber-500" : "bg-indigo-600"
                  }`}
                  style={{ width: `${Math.min(100, router.memoryPct)}%` }}
                  aria-hidden="true"
                />
              </div>
            </div>

            <div>
              <div className="flex justify-between text-[11px] text-slate-600">
                <span>Latency Snapshot</span>
                <span className="tabular-nums font-semibold text-slate-900">
                  {router.latencyMs} ms
                </span>
              </div>
              <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className={`h-full rounded-full ${
                    router.latencyMs >= 80 ? "bg-rose-500" : "bg-emerald-600"
                  }`}
                  style={{ width: `${Math.min(100, Math.round((router.latencyMs / 200) * 100))}%` }}
                  aria-hidden="true"
                />
              </div>
            </div>
          </div>
        </article>
      ))}
    </div>
  );
}
