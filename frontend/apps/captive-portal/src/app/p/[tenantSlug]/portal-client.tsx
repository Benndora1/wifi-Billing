"use client";

import type {
  PortalCredentialClaimResponse,
  PortalPaymentStatusResponse,
  PublicPortalConfig,
  PublicPortalPackage,
  VoucherRedeemResponse,
} from "@wiflow/types";
import { useCallback, useEffect, useRef, useState } from "react";

import { HotspotConnectCard } from "@/components/HotspotConnectCard";
import {
  claimPortalCredentials,
  fetchPortalPaymentStatus,
  generateOpaqueIdempotencyKey,
  initiatePortalStkPush,
  isSafeHotspotLoginUrl,
  isSafeImageUrl,
  normalizePhoneToE164,
  PortalApiError,
  redeemPortalVoucher,
} from "@/lib/portal-api";

type PortalTab = "mpesa" | "voucher";

type PurchasePhase =
  | "IDLE"
  | "POLLING"
  | "CLAIMING"
  | "CLAIM_RETRYABLE"
  | "CLAIMED_HANDOFF"
  | "ALREADY_CLAIMED"
  | "FAILED"
  | "RECONCILIATION_REQUIRED"
  | "TOKEN_EXPIRED"
  | "REPLAY_WITHOUT_TOKENS";

interface PurchaseSession {
  phase: PurchasePhase;
  paymentIntentId: string;
  internalReference: string;
  packageName: string;
  expectedAmount: string;
  currencyCode: string;
  /** Strictly in-memory; NEVER persisted to localStorage, sessionStorage, cookies, or URL. */
  statusToken: string | null;
  /** Strictly in-memory; NEVER persisted to localStorage, sessionStorage, cookies, or URL. */
  claimToken: string | null;
  /** Stable per-purchase claim nonce so bounded lost-response recovery reuses the exact key. */
  claimIdempotencyKey: string;
  portalStatus: string;
  statusMessage: string;
  pollWarning: string | null;
  claimedCredentials: PortalCredentialClaimResponse | null;
}

function formatValidity(minutes: number | null): string {
  if (!minutes) return "Flexible";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 1440) {
    const hrs = Math.round(minutes / 60);
    return `${hrs} hr${hrs === 1 ? "" : "s"}`;
  }
  const days = Math.round(minutes / 1440);
  return `${days} day${days === 1 ? "" : "s"}`;
}

function formatSpeed(kbps: number): string {
  if (kbps >= 1000) {
    const mbps = kbps / 1000;
    return `${Number.isInteger(mbps) ? mbps : mbps.toFixed(1)} Mbps`;
  }
  return `${kbps} Kbps`;
}

function formatPackageSpecs(pkg: PublicPortalPackage): string {
  const parts = [formatValidity(pkg.validity_minutes), `Up to ${formatSpeed(pkg.download_kbps)}`];
  if (pkg.is_unlimited) {
    parts.push("Unlimited (FUP)");
  } else if (pkg.data_allowance_mb) {
    parts.push(
      pkg.data_allowance_mb >= 1024
        ? `${(pkg.data_allowance_mb / 1024).toFixed(1)} GB`
        : `${pkg.data_allowance_mb} MB`,
    );
  }
  if (pkg.concurrent_session_limit > 1) {
    parts.push(`${pkg.concurrent_session_limit} devices`);
  }
  return parts.join(" · ");
}

function progressStepIndex(portalStatus: string, phase: PurchasePhase): number {
  if (phase === "CLAIMED_HANDOFF" || phase === "ALREADY_CLAIMED") return 3;
  if (phase === "CLAIMING" || phase === "CLAIM_RETRYABLE" || portalStatus === "ACTIVE") return 3;
  if (portalStatus === "PROVISIONING") return 2;
  if (portalStatus === "CONFIRMED") return 1;
  return 0;
}

const PROGRESS_STEPS = [
  "M-Pesa Prompt",
  "Payment Verified",
  "Activating Wi-Fi",
  "Connecting",
] as const;

export default function CaptivePortalClient({
  config,
  linkLoginOnly,
  macAddress,
  dstUrl,
  routerError,
  pollIntervalMs = 2500,
}: {
  config: PublicPortalConfig;
  linkLoginOnly: string | null;
  macAddress: string | null;
  dstUrl: string | null;
  routerError: string | null;
  pollIntervalMs?: number;
}) {
  const hasPackages = config.packages.length > 0;
  const [activeTab, setActiveTab] = useState<PortalTab>(hasPackages ? "mpesa" : "voucher");

  // Voucher state
  const [code, setCode] = useState("");
  const [voucherPhone, setVoucherPhone] = useState("");
  const [voucherLoading, setVoucherLoading] = useState(false);
  const [redeemed, setRedeemed] = useState<VoucherRedeemResponse | null>(null);

  // M-Pesa checkout state
  const [selectedPackageId, setSelectedPackageId] = useState<string>(
    config.packages[0]?.id ?? "",
  );
  const [mpesaPhone, setMpesaPhone] = useState("");
  const [stkSubmitting, setStkSubmitting] = useState(false);
  const [purchase, setPurchase] = useState<PurchaseSession | null>(null);
  const [pollRestartNonce, setPollRestartNonce] = useState(0);

  // Shared error banner
  const [error, setError] = useState<string | null>(routerError);

  // Stable STK Idempotency-Key per (packageId, normalizedPhone) attempt
  const stkIdempotencyRef = useRef<{ signature: string; key: string } | null>(null);
  const mountedRef = useRef(true);
  const pollTimerRef = useRef<number | null>(null);
  const claimInFlightRef = useRef(false);

  const safeLoginUrl = isSafeHotspotLoginUrl(linkLoginOnly) ? linkLoginOnly : null;
  const safeLogoUrl = isSafeImageUrl(config.logo_url) ? config.logo_url : null;
  const brandColor = config.primary_color || "#0284C7";
  const selectedPackage =
    config.packages.find((pkg) => pkg.id === selectedPackageId) ?? config.packages[0] ?? null;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
      }
    };
  }, []);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const executeClaim = useCallback(
    async (sessionSnapshot: {
      paymentIntentId: string;
      claimToken: string;
      claimIdempotencyKey: string;
    }) => {
      if (claimInFlightRef.current) return;
      claimInFlightRef.current = true;
      clearPollTimer();

      setPurchase((prev) =>
        prev
          ? {
              ...prev,
              phase: "CLAIMING",
              pollWarning: null,
              statusMessage: "Wi-Fi is ready! Retrieving your hotspot login...",
            }
          : prev,
      );

      try {
        const claimed = await claimPortalCredentials(
          config.tenant_slug,
          sessionSnapshot.paymentIntentId,
          sessionSnapshot.claimToken,
          sessionSnapshot.claimIdempotencyKey,
        );
        if (!mountedRef.current) return;

        // Clear ephemeral bearer tokens once credentials have been claimed.
        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                phase: "CLAIMED_HANDOFF",
                portalStatus: "ACTIVE",
                statusToken: null,
                claimToken: null,
                pollWarning: null,
                statusMessage: claimed.message,
                claimedCredentials: claimed,
              }
            : prev,
        );
      } catch (err) {
        if (!mountedRef.current) return;

        if (err instanceof PortalApiError) {
          if (err.status === 409 && err.code === "CREDENTIALS_NOT_READY") {
            // Backend reports provisioning is not ready yet; resume polling.
            setPurchase((prev) =>
              prev
                ? {
                    ...prev,
                    phase: "POLLING",
                    statusMessage: "Finalizing Wi-Fi activation...",
                  }
                : prev,
            );
            return;
          }

          if (err.status === 410) {
            setPurchase((prev) =>
              prev
                ? {
                    ...prev,
                    phase: "ALREADY_CLAIMED",
                    statusToken: null,
                    claimToken: null,
                    statusMessage: err.message,
                  }
                : prev,
            );
            return;
          }

          if (err.status === 401) {
            setPurchase((prev) =>
              prev
                ? {
                    ...prev,
                    phase: "TOKEN_EXPIRED",
                    statusToken: null,
                    claimToken: null,
                    statusMessage:
                      "Your credential claim session expired before login completed. Please contact support with your reference.",
                  }
                : prev,
            );
            return;
          }
        }

        // Network error or 5xx: preserve the EXACT same claimToken and claimIdempotencyKey
        // so the user can retry safely within the backend's bounded lost-response recovery window.
        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                phase: "CLAIM_RETRYABLE",
                statusMessage:
                  "Connection interrupted while retrieving your Wi-Fi login. Tap Retry Wi-Fi Login to recover safely.",
              }
            : prev,
        );
      } finally {
        claimInFlightRef.current = false;
      }
    },
    [clearPollTimer, config.tenant_slug],
  );

  const pollOnce = useCallback(
    async (
      paymentIntentId: string,
      statusToken: string,
      claimToken: string | null,
      claimIdempotencyKey: string,
    ): Promise<boolean> => {
      try {
        const res: PortalPaymentStatusResponse = await fetchPortalPaymentStatus(
          config.tenant_slug,
          paymentIntentId,
          statusToken,
        );
        if (!mountedRef.current) return false;

        if (res.portal_status === "FAILED") {
          setPurchase((prev) =>
            prev
              ? {
                  ...prev,
                  phase: "FAILED",
                  portalStatus: res.portal_status,
                  statusToken: null,
                  claimToken: null,
                  pollWarning: null,
                  statusMessage: res.message,
                }
              : prev,
          );
          return false;
        }

        if (res.portal_status === "RECONCILIATION_REQUIRED") {
          setPurchase((prev) =>
            prev
              ? {
                  ...prev,
                  phase: "RECONCILIATION_REQUIRED",
                  portalStatus: res.portal_status,
                  statusToken: null,
                  claimToken: null,
                  pollWarning: null,
                  statusMessage: res.message,
                }
              : prev,
          );
          return false;
        }

        if (res.portal_status === "ACTIVE") {
          if (res.credentials_claimed) {
            setPurchase((prev) =>
              prev
                ? {
                    ...prev,
                    phase: "ALREADY_CLAIMED",
                    portalStatus: "ACTIVE",
                    statusToken: null,
                    claimToken: null,
                    pollWarning: null,
                    statusMessage:
                      "Wi-Fi credentials for this purchase have already been claimed.",
                  }
                : prev,
            );
            return false;
          }

          if (res.credentials_ready && claimToken) {
            setPurchase((prev) =>
              prev
                ? {
                    ...prev,
                    portalStatus: "ACTIVE",
                    pollWarning: null,
                    statusMessage: res.message,
                  }
                : prev,
            );
            void executeClaim({
              paymentIntentId,
              claimToken,
              claimIdempotencyKey,
            });
            return false;
          }
        }

        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                portalStatus: res.portal_status,
                pollWarning: null,
                statusMessage: res.message,
              }
            : prev,
        );
        return true;
      } catch (err) {
        if (!mountedRef.current) return false;

        if (err instanceof PortalApiError && err.status === 401) {
          setPurchase((prev) =>
            prev
              ? {
                  ...prev,
                  phase: "TOKEN_EXPIRED",
                  statusToken: null,
                  claimToken: null,
                  pollWarning: null,
                  statusMessage:
                    "Your payment status session expired. If you already paid via M-Pesa, contact support with your reference.",
                }
              : prev,
          );
          return false;
        }

        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                pollWarning: "Temporary network interruption — retrying status check...",
              }
            : prev,
        );
        return true;
      }
    },
    [config.tenant_slug, executeClaim],
  );

  const pollingPhase = purchase?.phase ?? null;
  const pollingIntentId = purchase?.paymentIntentId ?? null;
  const pollingStatusToken = purchase?.statusToken ?? null;
  const pollingClaimToken = purchase?.claimToken ?? null;
  const pollingClaimKey = purchase?.claimIdempotencyKey ?? null;

  // Sequential polling loop while purchase.phase === "POLLING"
  useEffect(() => {
    if (
      pollingPhase !== "POLLING" ||
      !pollingIntentId ||
      !pollingStatusToken ||
      !pollingClaimKey
    ) {
      clearPollTimer();
      return;
    }

    let cancelled = false;

    const scheduleNext = () => {
      if (cancelled || !mountedRef.current) return;
      pollTimerRef.current = window.setTimeout(async () => {
        if (cancelled || !mountedRef.current) return;
        const shouldContinue = await pollOnce(
          pollingIntentId,
          pollingStatusToken,
          pollingClaimToken,
          pollingClaimKey,
        );
        if (shouldContinue && !cancelled && mountedRef.current) {
          scheduleNext();
        }
      }, pollIntervalMs);
    };

    scheduleNext();

    return () => {
      cancelled = true;
      clearPollTimer();
    };
  }, [
    clearPollTimer,
    pollIntervalMs,
    pollOnce,
    pollRestartNonce,
    pollingClaimKey,
    pollingClaimToken,
    pollingIntentId,
    pollingPhase,
    pollingStatusToken,
  ]);

  function handleResetPurchase() {
    clearPollTimer();
    stkIdempotencyRef.current = null;
    setPurchase(null);
    setError(null);
  }

  async function handleMpesaSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (stkSubmitting) return;
    setError(null);

    if (!selectedPackage) {
      setError("Please select an internet package first.");
      return;
    }

    const normalizedPhone = normalizePhoneToE164(mpesaPhone);
    if (!normalizedPhone) {
      setError("Enter a valid mobile number (e.g. 0712345678 or +254712345678).");
      return;
    }

    const signature = `${selectedPackage.id}|${normalizedPhone}|${macAddress || ""}`;
    if (!stkIdempotencyRef.current || stkIdempotencyRef.current.signature !== signature) {
      stkIdempotencyRef.current = {
        signature,
        key: generateOpaqueIdempotencyKey("stk"),
      };
    }
    const idempotencyKey = stkIdempotencyRef.current.key;

    setStkSubmitting(true);
    try {
      const res = await initiatePortalStkPush(
        config.tenant_slug,
        {
          internet_package_id: selectedPackage.id,
          payer_phone_e164: normalizedPhone,
          mac_address: macAddress || null,
        },
        idempotencyKey,
      );
      if (!mountedRef.current) return;

      const claimIdempotencyKey = generateOpaqueIdempotencyKey("claim");

      if (res.status === "RECONCILIATION_REQUIRED") {
        setPurchase({
          phase: "RECONCILIATION_REQUIRED",
          paymentIntentId: res.payment_intent_id,
          internalReference: res.internal_reference,
          packageName: res.package_name,
          expectedAmount: res.expected_amount,
          currencyCode: res.currency_code,
          statusToken: null,
          claimToken: null,
          claimIdempotencyKey,
          portalStatus: "RECONCILIATION_REQUIRED",
          statusMessage: res.message,
          pollWarning: null,
          claimedCredentials: null,
        });
        return;
      }

      if (res.status === "FAILED" || res.status === "EXPIRED") {
        // Allow a fresh initiation on next attempt
        stkIdempotencyRef.current = null;
        setPurchase({
          phase: "FAILED",
          paymentIntentId: res.payment_intent_id,
          internalReference: res.internal_reference,
          packageName: res.package_name,
          expectedAmount: res.expected_amount,
          currencyCode: res.currency_code,
          statusToken: null,
          claimToken: null,
          claimIdempotencyKey,
          portalStatus: "FAILED",
          statusMessage: res.message,
          pollWarning: null,
          claimedCredentials: null,
        });
        return;
      }

      if (!res.status_token || !res.claim_token) {
        // Idempotency-Key replay does not re-issue plaintext tokens.
        setPurchase({
          phase: "REPLAY_WITHOUT_TOKENS",
          paymentIntentId: res.payment_intent_id,
          internalReference: res.internal_reference,
          packageName: res.package_name,
          expectedAmount: res.expected_amount,
          currencyCode: res.currency_code,
          statusToken: null,
          claimToken: null,
          claimIdempotencyKey,
          portalStatus: "PENDING",
          statusMessage:
            "This payment request was already submitted. Check your phone for the M-Pesa prompt or contact support with your reference.",
          pollWarning: null,
          claimedCredentials: null,
        });
        return;
      }

      setPurchase({
        phase: "POLLING",
        paymentIntentId: res.payment_intent_id,
        internalReference: res.internal_reference,
        packageName: res.package_name,
        expectedAmount: res.expected_amount,
        currencyCode: res.currency_code,
        statusToken: res.status_token,
        claimToken: res.claim_token,
        claimIdempotencyKey,
        portalStatus: "PENDING",
        statusMessage: res.message,
        pollWarning: null,
        claimedCredentials: null,
      });
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof PortalApiError) {
        setError(err.message);
      } else {
        setError(
          "Network error while sending the M-Pesa prompt. Tap Pay again to safely check or retry.",
        );
      }
    } finally {
      if (mountedRef.current) {
        setStkSubmitting(false);
      }
    }
  }

  async function handleManualStatusCheck() {
    if (!purchase || purchase.phase !== "POLLING" || !purchase.statusToken) return;
    clearPollTimer();
    const shouldContinue = await pollOnce(
      purchase.paymentIntentId,
      purchase.statusToken,
      purchase.claimToken,
      purchase.claimIdempotencyKey,
    );
    if (shouldContinue && mountedRef.current) {
      setPollRestartNonce((n) => n + 1);
    }
  }

  async function handleRetryClaim() {
    if (!purchase || purchase.phase !== "CLAIM_RETRYABLE" || !purchase.claimToken) return;
    await executeClaim({
      paymentIntentId: purchase.paymentIntentId,
      claimToken: purchase.claimToken,
      claimIdempotencyKey: purchase.claimIdempotencyKey,
    });
  }

  async function handleRedeem(event: React.FormEvent) {
    event.preventDefault();
    if (voucherLoading) return;
    setError(null);
    setVoucherLoading(true);

    try {
      const normalizedOptionalPhone = voucherPhone.trim()
        ? normalizePhoneToE164(voucherPhone)
        : null;
      if (voucherPhone.trim() && !normalizedOptionalPhone) {
        setError("Enter a valid phone number (e.g. +254712345678) or leave it blank.");
        setVoucherLoading(false);
        return;
      }

      const data = await redeemPortalVoucher(config.tenant_slug, {
        code: code.trim(),
        phone_e164: normalizedOptionalPhone,
        mac_address: macAddress || null,
      });
      if (!mountedRef.current) return;
      setRedeemed(data);
    } catch (err) {
      if (!mountedRef.current) return;
      if (err instanceof PortalApiError) {
        setError(err.message);
      } else {
        setError("Network error while contacting the portal server. Please retry.");
      }
    } finally {
      if (mountedRef.current) {
        setVoucherLoading(false);
      }
    }
  }

  const supportLine = [config.support_phone_e164, config.support_email].filter(Boolean).join(" · ");

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col px-4 py-6">
      <header
        className="rounded-xl p-5 text-white shadow-sm"
        style={{ backgroundColor: brandColor }}
      >
        <div className="flex items-center gap-3">
          {safeLogoUrl && (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={safeLogoUrl}
              alt={`${config.brand_name} logo`}
              className="h-10 w-10 rounded-lg bg-white/95 object-contain p-1"
            />
          )}
          <div>
            <h1 className="text-xl font-semibold leading-tight">{config.brand_name}</h1>
            <p className="mt-0.5 text-xs opacity-90">
              {config.portal_welcome_message || "Fast, reliable Wi-Fi access."}
            </p>
          </div>
        </div>
      </header>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700"
        >
          {error}
        </div>
      )}

      {!redeemed && !purchase && (
        <div
          role="tablist"
          aria-label="Connection method"
          className="mt-4 grid grid-cols-2 gap-1 rounded-xl border border-slate-200 bg-slate-100 p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "mpesa"}
            onClick={() => {
              setActiveTab("mpesa");
              setError(null);
            }}
            className={`rounded-lg px-3 py-2 text-xs font-semibold transition ${
              activeTab === "mpesa"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            Buy with M-Pesa
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "voucher"}
            onClick={() => {
              setActiveTab("voucher");
              setError(null);
            }}
            className={`rounded-lg px-3 py-2 text-xs font-semibold transition ${
              activeTab === "voucher"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            Redeem Voucher
          </button>
        </div>
      )}

      {/* Voucher Handoff View */}
      {redeemed && (
        <HotspotConnectCard
          title="Voucher Activated"
          message={redeemed.message}
          packageName={redeemed.package_name}
          rateLimit={redeemed.rate_limit}
          expiresAt={redeemed.expires_at}
          hotspotUsername={redeemed.hotspot_username}
          hotspotPassword={redeemed.hotspot_password}
          safeLoginUrl={safeLoginUrl}
          dstUrl={dstUrl}
          primaryColor="#059669"
        />
      )}

      {/* M-Pesa Claimed Handoff View */}
      {purchase?.phase === "CLAIMED_HANDOFF" && purchase.claimedCredentials && (
        <HotspotConnectCard
          title="Payment Verified — Wi-Fi Ready"
          message={purchase.claimedCredentials.message}
          packageName={purchase.claimedCredentials.package_name}
          rateLimit={purchase.claimedCredentials.rate_limit}
          expiresAt={purchase.claimedCredentials.expires_at}
          hotspotUsername={purchase.claimedCredentials.hotspot_username}
          hotspotPassword={purchase.claimedCredentials.hotspot_password}
          safeLoginUrl={safeLoginUrl}
          dstUrl={dstUrl}
          primaryColor="#059669"
        />
      )}

      {/* M-Pesa Active / Recovery / Terminal Status Panel */}
      {purchase && purchase.phase !== "CLAIMED_HANDOFF" && (
        <section
          aria-live="polite"
          className="mt-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-slate-900">{purchase.packageName}</h2>
              <p className="text-xs text-slate-500">
                {purchase.currencyCode} {purchase.expectedAmount} · Ref{" "}
                <span className="font-mono font-medium text-slate-700">
                  {purchase.internalReference}
                </span>
              </p>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                purchase.phase === "FAILED"
                  ? "bg-rose-100 text-rose-700"
                  : purchase.phase === "RECONCILIATION_REQUIRED" ||
                      purchase.phase === "TOKEN_EXPIRED" ||
                      purchase.phase === "REPLAY_WITHOUT_TOKENS"
                    ? "bg-amber-100 text-amber-800"
                    : purchase.phase === "ALREADY_CLAIMED"
                      ? "bg-slate-100 text-slate-700"
                      : "bg-sky-100 text-sky-800"
              }`}
            >
              {purchase.portalStatus.replaceAll("_", " ")}
            </span>
          </div>

          {/* Step progress bar for active payment/provisioning */}
          {(purchase.phase === "POLLING" ||
            purchase.phase === "CLAIMING" ||
            purchase.phase === "CLAIM_RETRYABLE") && (
            <ol aria-label="Payment progress" className="mt-4 grid grid-cols-4 gap-1.5">
              {PROGRESS_STEPS.map((label, idx) => {
                const currentIdx = progressStepIndex(purchase.portalStatus, purchase.phase);
                const done = idx < currentIdx;
                const active = idx === currentIdx;
                return (
                  <li key={label} className="text-center">
                    <div
                      className={`mx-auto h-1.5 w-full rounded-full ${
                        done
                          ? "bg-emerald-500"
                          : active
                            ? "animate-pulse bg-sky-500"
                            : "bg-slate-200"
                      }`}
                    />
                    <span
                      className={`mt-1 block text-[10px] leading-tight ${
                        done || active ? "font-semibold text-slate-800" : "text-slate-400"
                      }`}
                    >
                      {label}
                    </span>
                  </li>
                );
              })}
            </ol>
          )}

          <p className="mt-4 text-sm text-slate-700">{purchase.statusMessage}</p>

          {purchase.pollWarning && (
            <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              {purchase.pollWarning}
            </p>
          )}

          {purchase.phase === "RECONCILIATION_REQUIRED" && (
            <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              <p className="font-semibold">Do not pay again yet.</p>
              <p className="mt-1">
                Check your phone for an M-Pesa confirmation SMS. If money was deducted, share
                reference <span className="font-mono font-semibold">{purchase.internalReference}</span>{" "}
                with hotspot support{supportLine ? ` (${supportLine})` : ""}.
              </p>
            </div>
          )}

          {(purchase.phase === "TOKEN_EXPIRED" ||
            purchase.phase === "REPLAY_WITHOUT_TOKENS" ||
            purchase.phase === "ALREADY_CLAIMED") &&
            supportLine && (
              <p className="mt-3 text-xs text-slate-600">
                Need help? Contact support at <span className="font-medium">{supportLine}</span>{" "}
                with reference{" "}
                <span className="font-mono font-semibold">{purchase.internalReference}</span>.
              </p>
            )}

          <div className="mt-4 flex flex-col gap-2">
            {purchase.phase === "POLLING" && (
              <button
                type="button"
                onClick={handleManualStatusCheck}
                className="w-full rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Check Status Now
              </button>
            )}

            {purchase.phase === "CLAIM_RETRYABLE" && (
              <button
                type="button"
                onClick={handleRetryClaim}
                style={{ backgroundColor: brandColor }}
                className="w-full rounded-lg px-4 py-2.5 text-sm font-medium text-white"
              >
                Retry Wi-Fi Login
              </button>
            )}

            {(purchase.phase === "FAILED" ||
              purchase.phase === "RECONCILIATION_REQUIRED" ||
              purchase.phase === "TOKEN_EXPIRED" ||
              purchase.phase === "REPLAY_WITHOUT_TOKENS" ||
              purchase.phase === "ALREADY_CLAIMED") && (
              <button
                type="button"
                onClick={handleResetPurchase}
                style={{ backgroundColor: brandColor }}
                className="w-full rounded-lg px-4 py-2.5 text-sm font-medium text-white"
              >
                Start New Purchase
              </button>
            )}
          </div>
        </section>
      )}

      {/* Main Checkout / Voucher Forms */}
      {!redeemed && !purchase && activeTab === "mpesa" && (
        <section className="mt-4 space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <h2 className="text-sm font-semibold text-slate-900">1. Choose a Wi-Fi Package</h2>
            {config.packages.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">
                No active packages are published for M-Pesa checkout yet. Switch to Redeem Voucher
                if you have a voucher code.
              </p>
            ) : (
              <div role="radiogroup" aria-label="Wi-Fi packages" className="mt-3 grid grid-cols-1 gap-2.5">
                {config.packages.map((pkg) => {
                  const isSelected = selectedPackage?.id === pkg.id;
                  return (
                    <button
                      key={pkg.id}
                      type="button"
                      role="radio"
                      aria-checked={isSelected}
                      onClick={() => {
                        setSelectedPackageId(pkg.id);
                        setError(null);
                      }}
                      className={`w-full rounded-xl border p-3.5 text-left transition ${
                        isSelected
                          ? "border-sky-600 bg-sky-50/60 ring-1 ring-sky-600"
                          : "border-slate-200 bg-white hover:border-slate-300"
                      }`}
                    >
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="text-sm font-semibold text-slate-900">{pkg.name}</span>
                        <span className="shrink-0 text-sm font-bold text-slate-900">
                          {pkg.currency_code} {pkg.price}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-slate-600">{formatPackageSpecs(pkg)}</p>
                      {pkg.description && (
                        <p className="mt-1 text-[11px] text-slate-500">{pkg.description}</p>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {selectedPackage && (
            <form
              onSubmit={handleMpesaSubmit}
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
            >
              <h2 className="text-sm font-semibold text-slate-900">2. Pay with M-Pesa</h2>
              <p className="mt-1 text-xs text-slate-600">
                Enter your M-Pesa phone number. You will receive an STK Push prompt for{" "}
                <span className="font-semibold text-slate-900">
                  {selectedPackage.currency_code} {selectedPackage.price}
                </span>
                .
              </p>

              <div className="mt-3">
                <label
                  htmlFor="mpesaPhone"
                  className="block text-xs font-medium text-slate-700"
                >
                  M-Pesa phone number
                </label>
                <input
                  id="mpesaPhone"
                  type="tel"
                  inputMode="tel"
                  autoComplete="tel"
                  required
                  placeholder="0712345678 or +254712345678"
                  value={mpesaPhone}
                  onChange={(e) => setMpesaPhone(e.target.value)}
                  disabled={stkSubmitting}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={stkSubmitting}
                style={{ backgroundColor: brandColor }}
                className="mt-4 w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:opacity-95 disabled:opacity-50"
              >
                {stkSubmitting
                  ? "Sending M-Pesa prompt..."
                  : `Pay ${selectedPackage.currency_code} ${selectedPackage.price} with M-Pesa`}
              </button>
            </form>
          )}
        </section>
      )}

      {!redeemed && !purchase && activeTab === "voucher" && (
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
                disabled={voucherLoading}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm uppercase tracking-wider"
              />
            </div>

            <div>
              <label htmlFor="voucherPhone" className="block text-xs font-medium text-slate-700">
                Phone number (optional)
              </label>
              <input
                id="voucherPhone"
                type="tel"
                placeholder="+254712345678"
                value={voucherPhone}
                onChange={(e) => setVoucherPhone(e.target.value)}
                disabled={voucherLoading}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <button
              type="submit"
              disabled={voucherLoading}
              style={{ backgroundColor: brandColor }}
              className="w-full rounded-lg px-4 py-2.5 text-sm font-medium text-white disabled:opacity-50"
            >
              {voucherLoading ? "Validating voucher..." : "Connect with Voucher"}
            </button>
          </form>
        </section>
      )}

      <footer className="mt-auto pt-6 text-center text-xs text-slate-500">
        {supportLine && <p>Support: {supportLine}</p>}
        <p className="mt-1">By connecting, you agree to the operator&apos;s acceptable use terms.</p>
      </footer>
    </main>
  );
}
