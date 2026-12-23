export interface DistributionSegment {
  key: string;
  label: string;
  count: number;
  colorClass: string;
  dotClass: string;
}

export interface DistributionBarProps {
  title: string;
  subtitle?: string;
  segments: DistributionSegment[];
  emptyMessage?: string;
}

/**
 * Accessible, responsive status-distribution bar chart backed by authoritative server counts.
 */
export function DistributionBar({
  title,
  subtitle,
  segments,
  emptyMessage = "No data recorded yet.",
}: DistributionBarProps) {
  const total = segments.reduce((sum, seg) => sum + Math.max(0, seg.count), 0);

  return (
    <div className="rounded-xl border border-border-subtle bg-surface-card p-5 shadow-xs">
      <div className="flex items-baseline justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-ink-primary">{title}</h3>
          {subtitle && <p className="mt-0.5 text-xs text-ink-muted">{subtitle}</p>}
        </div>
        <span className="text-xs font-semibold text-ink-secondary">{total} total</span>
      </div>

      {total === 0 ? (
        <p className="mt-4 text-xs text-ink-muted">{emptyMessage}</p>
      ) : (
        <>
          <div
            role="img"
            aria-label={`${title}: ${segments.map((s) => `${s.label} ${s.count}`).join(", ")}`}
            className="mt-4 flex h-3 w-full overflow-hidden rounded-full bg-surface-subtle"
          >
            {segments
              .filter((s) => s.count > 0)
              .map((seg) => {
                const pct = (seg.count / total) * 100;
                return (
                  <div
                    key={seg.key}
                    style={{ width: `${pct}%` }}
                    title={`${seg.label}: ${seg.count} (${Math.round(pct)}%)`}
                    className={`${seg.colorClass} transition-[width] duration-300`}
                  />
                );
              })}
          </div>

          <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-2 text-xs sm:grid-cols-3">
            {segments.map((seg) => {
              const pct = total > 0 ? Math.round((seg.count / total) * 100) : 0;
              return (
                <div key={seg.key} className="flex items-center justify-between gap-2">
                  <dt className="flex items-center gap-1.5 text-ink-secondary">
                    <span
                      aria-hidden="true"
                      className={`h-2 w-2 shrink-0 rounded-full ${seg.dotClass}`}
                    />
                    <span className="truncate">{seg.label}</span>
                  </dt>
                  <dd className="font-semibold text-ink-primary">
                    {seg.count}{" "}
                    <span className="font-normal text-ink-muted">({pct}%)</span>
                  </dd>
                </div>
              );
            })}
          </dl>
        </>
      )}
    </div>
  );
}
