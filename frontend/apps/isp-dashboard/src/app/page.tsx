import type { HealthResponse } from "@wiflow/types";
import Link from "next/link";

export const dynamic = "force-dynamic";

async function fetchBackendHealth(): Promise<{
  reachable: boolean;
  data: HealthResponse | null;
}> {
  const apiBase =
    process.env.INTERNAL_API_BASE_URL ||
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    "http://localhost:8000";

  try {
    const response = await fetch(`${apiBase}/api/v1/health`, {
      cache: "no-store",
      signal: AbortSignal.timeout(4000),
    });
    const data = (await response.json()) as HealthResponse;
    return { reachable: true, data };
  } catch {
    return { reachable: false, data: null };
  }
}

function StatusBadge({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
        ok
          ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
          : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
      }`}
    >
      {label}
    </span>
  );
}

export default async function HomePage() {
  const { reachable, data } = await fetchBackendHealth();

  return (
    <main className="mx-auto flex min-h-screen max-w-2xl flex-col justify-center px-6 py-12">
      <div className="rounded-xl border border-border bg-card p-8 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wider text-primary">
          WiFlow — ISP Operations Platform
        </p>
        <h1 className="mt-2 text-2xl font-semibold text-foreground">
          WiFlow ISP Dashboard
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Live connectivity check between Next.js and FastAPI{" "}
          <code className="rounded bg-muted px-1.5 py-0.5 text-xs">
            /api/v1/health
          </code>
          .
        </p>

        <div className="mt-6 space-y-3 border-t border-border pt-6">
          <div className="flex items-center justify-between text-sm">
            <span className="font-medium text-foreground">Backend API</span>
            <StatusBadge
              ok={reachable && data?.status === "ok"}
              label={
                !reachable
                  ? "Unreachable"
                  : data?.status === "ok"
                    ? "Healthy"
                    : "Degraded"
              }
            />
          </div>

          <div className="flex items-center justify-between text-sm">
            <span className="font-medium text-foreground">PostgreSQL</span>
            <StatusBadge
              ok={data?.checks.database === "ok"}
              label={data?.checks.database ?? "unavailable"}
            />
          </div>

          <div className="flex items-center justify-between text-sm">
            <span className="font-medium text-foreground">Redis</span>
            <StatusBadge
              ok={data?.checks.redis === "ok"}
              label={data?.checks.redis ?? "unavailable"}
            />
          </div>
        </div>

        {data && (
          <dl className="mt-6 grid grid-cols-2 gap-4 rounded-lg bg-muted/50 p-4 text-xs text-muted-foreground">
            <div>
              <dt className="font-medium text-muted-foreground">Service</dt>
              <dd className="mt-0.5 text-foreground">{data.service}</dd>
            </div>
            <div>
              <dt className="font-medium text-muted-foreground">Version</dt>
              <dd className="mt-0.5 text-foreground">{data.version}</dd>
            </div>
            <div>
              <dt className="font-medium text-muted-foreground">Environment</dt>
              <dd className="mt-0.5 text-foreground">{data.environment}</dd>
            </div>
            <div>
              <dt className="font-medium text-muted-foreground">Checked At (UTC)</dt>
              <dd className="mt-0.5 text-foreground">{data.timestamp}</dd>
            </div>
          </dl>
        )}

        <div className="mt-6 flex items-center gap-3 border-t border-border pt-6">
          <Link
            href="/login"
            className="rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            Sign in
          </Link>
          <Link
            href="/dashboard"
            className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-foreground hover:bg-muted"
          >
            Open Dashboard
          </Link>
        </div>
      </div>
    </main>
  );
}
