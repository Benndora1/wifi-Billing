"use client";

import type { PublicPortalConfig, VoucherRedeemResponse } from "@wiflow/types";
import { useRef, useState } from "react";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

function isSafeHotspotLoginUrl(rawUrl: string | null): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function formatValidity(minutes: number | null): string {
  if (!minutes) return "Flexible";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 1440) return `${Math.round(minutes / 60)} hr`;
  return `${Math.round(minutes / 1440)} day(s)`;
}

export default function CaptivePortalClient({
  config,
  linkLoginOnly,
  macAddress,
  dstUrl,
  routerError,
}: {
  config: PublicPortalConfig;
  linkLoginOnly: string | null;
  macAddress: string | null;
  dstUrl: string | null;
  routerError: string | null;
}) {
  const [code, setCode] = useState("");
  const [phone, setPhone] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(routerError);
  const [redeemed, setRedeemed] = useState<VoucherRedeemResponse | null>(null);
  const loginFormRef = useRef<HTMLFormElement | null>(null);

  const safeLoginUrl = isSafeHotspotLoginUrl(linkLoginOnly) ? linkLoginOnly : null;

  async function handleRedeem(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setLoading(true);

    try {
      const res = await fetch(
        `${API_BASE}/api/v1/portal/${encodeURIComponent(config.tenant_slug)}/vouchers/redeem`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            code: code.trim(),
            phone_e164: phone.trim() || null,
            mac_address: macAddress || null,
          }),
        }
      );
      const body = await res.json();
      if (!res.ok) {
        const msg =
          typeof body?.detail === "string"
            ? body.detail
            : body?.detail?.message || "Unable to redeem voucher.";
        setError(msg);
        setLoading(false);
        return;
      }

      const data = body as VoucherRedeemResponse;
      setRedeemed(data);
      setLoading(false);

      if (safeLoginUrl) {
        setTimeout(() => {
          loginFormRef.current?.submit();
        }, 200);
      }
    } catch {
      setError("Network error while contacting the portal server. Please retry.");
      setLoading(false);
    }
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col px-4 py-6">
      <header
        className="rounded-xl p-5 text-white shadow-sm"
        style={{ backgroundColor: config.primary_color || "#0284C7" }}
      >
        <h1 className="text-xl font-semibold">{config.brand_name}</h1>
        <p className="mt-1 text-xs opacity-90">
          {config.portal_welcome_message || "Fast, reliable Wi-Fi access."}
        </p>
      </header>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700"
        >
          {error}
        </div>
      )}

      {redeemed ? (
        <section className="mt-4 rounded-xl border border-emerald-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-emerald-800">Voucher Activated</h2>
          <p className="mt-1 text-sm text-slate-600">{redeemed.message}</p>
          <dl className="mt-4 space-y-1 text-xs text-slate-700">
            <div>
              <span className="font-medium">Package:</span> {redeemed.package_name}
            </div>
            <div>
              <span className="font-medium">Speed Policy:</span> {redeemed.rate_limit}
            </div>
          </dl>

          {safeLoginUrl ? (
            <form ref={loginFormRef} method="post" action={safeLoginUrl} className="mt-4">
              <input type="hidden" name="username" value={redeemed.hotspot_username} />
              <input type="hidden" name="password" value={redeemed.hotspot_password} />
              {dstUrl && <input type="hidden" name="dst" value={dstUrl} />}
              <button
                type="submit"
                className="w-full rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white"
              >
                Connect to Wi-Fi Now
              </button>
            </form>
          ) : (
            <p className="mt-4 text-xs text-slate-500">
              No router login redirect URL was detected. Re-open this portal from your Wi-Fi
              hotspot sign-in prompt to complete router authentication.
            </p>
          )}
        </section>
      ) : (
        <section className="mt-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-base font-semibold text-slate-900">Redeem a Voucher</h2>
          <form onSubmit={handleRedeem} className="mt-3 space-y-3">
            <div>
              <label htmlFor="voucherCode" className="block text-xs font-medium text-slate-700">
                Voucher code
              </label>
              <input
                id="voucherCode"
                type="text"
                required
                placeholder="e.g. WF-ABCD1234"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm uppercase tracking-wider"
              />
            </div>

            <div>
              <label htmlFor="phone" className="block text-xs font-medium text-slate-700">
                Phone number (optional, E.164)
              </label>
              <input
                id="phone"
                type="tel"
                placeholder="+254712345678"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              style={{ backgroundColor: config.primary_color || "#0284C7" }}
              className="w-full rounded-lg px-4 py-2.5 text-sm font-medium text-white disabled:opacity-50"
            >
              {loading ? "Validating voucher..." : "Connect with Voucher"}
            </button>
          </form>
        </section>
      )}

      <section className="mt-5">
        <h2 className="text-sm font-semibold text-slate-800">Available Packages</h2>
        {config.packages.length === 0 ? (
          <p className="mt-2 text-xs text-slate-500">No active packages published yet.</p>
        ) : (
          <div className="mt-2 grid grid-cols-1 gap-3">
            {config.packages.map((pkg) => (
              <div
                key={pkg.id}
                className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              >
                <div className="flex items-baseline justify-between">
                  <h3 className="text-sm font-semibold text-slate-900">{pkg.name}</h3>
                  <span className="text-sm font-bold text-slate-900">
                    {pkg.currency_code} {pkg.price}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-600">
                  {formatValidity(pkg.validity_minutes)} · Up to{" "}
                  {Math.round(pkg.download_kbps / 1000)} Mbps down
                  {pkg.is_unlimited
                    ? " · Unlimited (FUP applies)"
                    : pkg.data_allowance_mb
                      ? ` · ${pkg.data_allowance_mb} MB`
                      : ""}
                </p>
              </div>
            ))}
          </div>
        )}
      </section>

      <footer className="mt-auto pt-6 text-center text-xs text-slate-500">
        {(config.support_phone_e164 || config.support_email) && (
          <p>
            Support: {config.support_phone_e164 || ""} {config.support_email || ""}
          </p>
        )}
        <p className="mt-1">By connecting, you agree to the operator&apos;s acceptable use terms.</p>
      </footer>
    </main>
  );
}
