"use client";

import { useEffect, useRef } from "react";

export interface HotspotConnectCardProps {
  title: string;
  message: string;
  packageName: string;
  rateLimit: string;
  expiresAt: string | null;
  hotspotUsername: string;
  hotspotPassword: string;
  safeLoginUrl: string | null;
  dstUrl: string | null;
  primaryColor?: string;
}

export function HotspotConnectCard({
  title,
  message,
  packageName,
  rateLimit,
  expiresAt,
  hotspotUsername,
  hotspotPassword,
  safeLoginUrl,
  dstUrl,
  primaryColor = "#059669",
}: HotspotConnectCardProps) {
  const loginFormRef = useRef<HTMLFormElement | null>(null);
  const autoSubmittedRef = useRef(false);

  useEffect(() => {
    if (!safeLoginUrl || autoSubmittedRef.current) return;
    autoSubmittedRef.current = true;
    const timer = window.setTimeout(() => {
      loginFormRef.current?.submit();
    }, 200);
    return () => window.clearTimeout(timer);
  }, [safeLoginUrl]);

  return (
    <section
      aria-live="polite"
      className="mt-4 rounded-xl border border-emerald-200 bg-white p-5 shadow-sm"
    >
      <div className="flex items-center gap-2">
        <span
          aria-hidden="true"
          className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-emerald-100 text-xs font-bold text-emerald-700"
        >
          ✓
        </span>
        <h2 className="text-base font-semibold text-emerald-800">{title}</h2>
      </div>
      <p className="mt-1.5 text-sm text-slate-600">{message}</p>

      <dl className="mt-4 space-y-1 rounded-lg bg-slate-50 p-3 text-xs text-slate-700">
        <div className="flex justify-between gap-2">
          <dt className="font-medium text-slate-500">Package</dt>
          <dd className="font-semibold text-slate-900">{packageName}</dd>
        </div>
        <div className="flex justify-between gap-2">
          <dt className="font-medium text-slate-500">Speed Policy</dt>
          <dd className="font-mono text-slate-800">{rateLimit}</dd>
        </div>
        {expiresAt && (
          <div className="flex justify-between gap-2">
            <dt className="font-medium text-slate-500">Valid Until</dt>
            <dd className="text-slate-800">{new Date(expiresAt).toLocaleString()}</dd>
          </div>
        )}
      </dl>

      {safeLoginUrl ? (
        <form ref={loginFormRef} method="post" action={safeLoginUrl} className="mt-4">
          <input type="hidden" name="username" value={hotspotUsername} />
          <input type="hidden" name="password" value={hotspotPassword} />
          {dstUrl && <input type="hidden" name="dst" value={dstUrl} />}
          <button
            type="submit"
            style={{ backgroundColor: primaryColor }}
            className="w-full rounded-lg px-4 py-2.5 text-sm font-medium text-white shadow-xs transition hover:opacity-95"
          >
            Connect to Wi-Fi Now
          </button>
          <p className="mt-2 text-center text-xs text-slate-500">
            Completing router sign-in automatically. Tap the button above if you are not
            redirected.
          </p>
        </form>
      ) : (
        <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">
          No router login redirect URL was detected. Re-open this portal from your Wi-Fi hotspot
          sign-in prompt to complete router authentication.
        </div>
      )}
    </section>
  );
}
