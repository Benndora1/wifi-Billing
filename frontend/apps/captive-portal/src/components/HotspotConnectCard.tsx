"use client";

import { useEffect, useRef, useState } from "react";

import { isSafeRedirectUrl } from "@/lib/portal-api";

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
  const [copiedField, setCopiedField] = useState<string | null>(null);
  const safeDstUrl = isSafeRedirectUrl(dstUrl) ? dstUrl : null;

  useEffect(() => {
    if (!safeLoginUrl || autoSubmittedRef.current) return;
    const timer = window.setTimeout(() => {
      if (autoSubmittedRef.current) return;
      autoSubmittedRef.current = true;
      loginFormRef.current?.submit();
    }, 200);
    return () => window.clearTimeout(timer);
  }, [safeLoginUrl]);

  async function handleCopyUsername() {
    if (!hotspotUsername || typeof navigator === "undefined" || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(hotspotUsername);
      setCopiedField("username");
      window.setTimeout(() => setCopiedField(null), 2500);
    } catch {
      // Clipboard unavailable in restricted browser context; ignore gracefully.
    }
  }

  return (
    <section
      aria-live="polite"
      className="mt-4 rounded-xl border border-emerald-200 bg-white p-5 shadow-sm"
    >
      <div className="flex items-center gap-2.5">
        <span
          aria-hidden="true"
          className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-emerald-100 text-sm font-bold text-emerald-700"
        >
          ✓
        </span>
        <div>
          <span className="inline-block rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
            Access Ready
          </span>
          <h2 className="mt-0.5 text-base font-semibold text-emerald-900">{title}</h2>
        </div>
      </div>
      <p className="mt-2 text-sm text-slate-700">{message}</p>

      <dl className="mt-4 space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-700">
        <div className="flex items-center justify-between gap-2">
          <dt className="font-medium text-slate-600">Package</dt>
          <dd className="font-semibold text-slate-900">{packageName}</dd>
        </div>
        <div className="flex items-center justify-between gap-2">
          <dt className="font-medium text-slate-600">Speed Policy</dt>
          <dd className="font-mono text-slate-900">{rateLimit}</dd>
        </div>
        {hotspotUsername && (
          <div className="flex items-center justify-between gap-2">
            <dt className="font-medium text-slate-600">Access ID</dt>
            <dd className="flex items-center gap-2">
              <span className="font-mono font-medium text-slate-900">{hotspotUsername}</span>
              <button
                type="button"
                onClick={() => void handleCopyUsername()}
                aria-label="Copy hotspot access ID"
                className="rounded border border-slate-300 bg-white px-2 py-0.5 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
              >
                {copiedField === "username" ? "Copied" : "Copy"}
              </button>
            </dd>
          </div>
        )}
        {expiresAt && (
          <div className="flex items-center justify-between gap-2">
            <dt className="font-medium text-slate-600">Valid Until</dt>
            <dd className="text-slate-900">{new Date(expiresAt).toLocaleString()}</dd>
          </div>
        )}
      </dl>

      {copiedField && (
        <p role="status" className="sr-only">
          Access ID copied to clipboard.
        </p>
      )}

      {safeLoginUrl ? (
        <form ref={loginFormRef} method="post" action={safeLoginUrl} className="mt-4">
          <input type="hidden" name="username" value={hotspotUsername} />
          <input type="hidden" name="password" value={hotspotPassword} />
          {safeDstUrl && <input type="hidden" name="dst" value={safeDstUrl} />}
          <button
            type="submit"
            style={{ backgroundColor: primaryColor }}
            className="min-h-[44px] w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:opacity-95"
          >
            Connect to Wi-Fi Now
          </button>
          <p className="mt-2 text-center text-xs text-slate-600">
            Completing router sign-in automatically. Tap the button above if you are not
            redirected.
          </p>
        </form>
      ) : (
        <div
          role="status"
          className="mt-4 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-900"
        >
          No trusted local router login URL was detected. Re-open this portal from your Wi-Fi
          hotspot sign-in prompt to complete router authentication.
        </div>
      )}
    </section>
  );
}
