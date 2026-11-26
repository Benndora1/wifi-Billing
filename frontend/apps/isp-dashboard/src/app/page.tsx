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
          ? "bg-emerald-100 text-emerald-800"
          : "bg-rose-100 text-rose-800"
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
      <div className="rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
        <p className="text-xs font-semibold uppercase tracking-wider text-sky-600">
          Milestone 1 — Foundation
        </p>
        <h1 className="mt-2 text-2xl font-semibold text-slate-900">
          WiFiFlow ISP Dashboard
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          Live connectivity check between Next.js and FastAPI{" "}
          <code className="rounded bg-slate-100 px-1.5 py-0.5 text-xs">
            /api/v1/health
          </code>
          .
        </p>

        <div className="mt-6 space-y-3 border-t border-slate-100 pt-6">
          <div className="flex items-center justify-between text-sm">
            <span className="font-medium text-slate-700">Backend API</span>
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
            <span className="font-medium text-slate-700">PostgreSQL</span>
            <StatusBadge
              ok={data?.checks.database === "ok"}
              label={data?.checks.database ?? "unavailable"}
            />
          </div>

          <div className="flex items-center justify-between text-sm">
            <span className="font-medium text-slate-700">Redis</span>
            <StatusBadge
              ok={data?.checks.redis === "ok"}
              label={data?.checks.redis ?? "unavailable"}
            />
          </div>
        </div>

        {data && (
          <dl className="mt-6 grid grid-cols-2 gap-4 rounded-lg bg-slate-50 p-4 text-xs text-slate-600">
            <div>
              <dt className="font-medium text-slate-500">Service</dt>
              <dd className="mt-0.5 text-slate-900">{data.service}</dd>
            </div>
            <div>
              <dt className="font-medium text-slate-500">Version</dt>
              <dd className="mt-0.5 text-slate-900">{data.version}</dd>
            </div>
            <div>
              <dt className="font-medium text-slate-500">Environment</dt>
              <dd className="mt-0.5 text-slate-900">{data.environment}</dd>
            </div>
            <div>
              <dt className="font-medium text-slate-500">Checked At (UTC)</dt>
              <dd className="mt-0.5 text-slate-900">{data.timestamp}</dd>
            </div>
          </dl>
        )}

        <div className="mt-6 flex items-center gap-3 border-t border-slate-100 pt-6">
          <Link
            href="/login"
            className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700"
          >
            Sign in
          </Link>
          <Link
            href="/dashboard"
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Open Dashboard
          </Link>
        </div>
      </div>
    </main>
  );
}
