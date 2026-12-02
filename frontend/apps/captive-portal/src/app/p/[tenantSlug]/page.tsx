import type { PublicPortalConfig } from "@wiflow/types";

import CaptivePortalClient from "./portal-client";

export const dynamic = "force-dynamic";

async function loadPortalConfig(tenantSlug: string): Promise<PublicPortalConfig | null> {
  const apiBase =
    process.env.INTERNAL_API_BASE_URL ||
    process.env.NEXT_PUBLIC_API_BASE_URL ||
    "http://localhost:8000";

  try {
    const res = await fetch(
      `${apiBase}/api/v1/portal/${encodeURIComponent(tenantSlug)}/config`,
      { cache: "no-store", signal: AbortSignal.timeout(4000) }
    );
    if (!res.ok) return null;
    return (await res.json()) as PublicPortalConfig;
  } catch {
    return null;
  }
}

export default async function TenantCaptivePortalPage({
  params,
  searchParams,
}: {
  params: Promise<{ tenantSlug: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { tenantSlug } = await params;
  const query = await searchParams;
  const config = await loadPortalConfig(tenantSlug);

  if (!config) {
    return (
      <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4 py-12 text-center">
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
          <h1 className="text-lg font-semibold text-slate-900">Portal Unavailable</h1>
          <p className="mt-2 text-sm text-slate-600">
            This Wi-Fi hotspot portal is currently unavailable. Please contact your network
            operator.
          </p>
        </div>
      </main>
    );
  }

  const pick = (key: string): string | null => {
    const val = query[key];
    return typeof val === "string" && val.trim() ? val.trim() : null;
  };

  return (
    <CaptivePortalClient
      key={config.tenant_slug}
      config={config}
      linkLoginOnly={pick("link-login-only")}
      macAddress={pick("mac")}
      dstUrl={pick("dst")}
      routerError={pick("error")}
      pesapalReturn={pick("pesapal_return") === "1"}
      pesapalCancelled={pick("pesapal_cancelled") === "1"}
      pesapalIntentId={pick("intent_id")}
    />
  );
}
