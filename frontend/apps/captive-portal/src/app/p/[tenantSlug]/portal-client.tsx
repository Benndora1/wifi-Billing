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
  buildSafeTelHref,
  buildSafeWhatsAppHref,
  claimPortalCredentials,
  fetchPortalPaymentStatus,
  generateOpaqueIdempotencyKey,
  initiatePortalPesapalCheckout,
  initiatePortalStkPush,
  isSafeHotspotLoginUrl,
  isSafeImageUrl,
  isSafePesapalRedirectUrl,
  isSafeRedirectUrl,
  normalizeBillingEmail,
  normalizePhoneToE164,
  PortalApiError,
  redeemPortalVoucher,
  sanitizeHexColor,
  sanitizeMacAddress,
} from "@/lib/portal-api";

type PortalTab = "mpesa" | "voucher";
type PaymentMethod = "MPESA" | "PESAPAL";

type PurchasePhase =
  | "IDLE"
  | "REDIRECTING"
  | "POLLING"
  | "POLL_PAUSED"
  | "CLAIMING"
  | "CLAIM_RETRYABLE"
  | "CLAIMED_HANDOFF"
  | "ALREADY_CLAIMED"
  | "FAILED"
  | "RECONCILIATION_REQUIRED"
  | "TOKEN_EXPIRED"
  | "REPLAY_WITHOUT_TOKENS";

interface PurchaseSession {
  provider: PaymentMethod;
  phase: PurchasePhase;
  paymentIntentId: string;
  internalReference: string;
  packageName: string;
  expectedAmount: string;
  currencyCode: string;
  /** Strictly in-memory (or ephemeral same-tab sessionStorage ONLY during Pesapal redirect). */
  statusToken: string | null;
  /** Strictly in-memory (or ephemeral same-tab sessionStorage ONLY during Pesapal redirect). */
  claimToken: string | null;
  /** Stable per-purchase claim nonce so bounded lost-response recovery reuses the exact key. */
  claimIdempotencyKey: string;
  portalStatus: string;
  statusMessage: string;
  pollWarning: string | null;
  redirectUrl?: string | null;
  claimedCredentials: PortalCredentialClaimResponse | null;
}

interface StoredPesapalHandoff {
  tenantSlug: string;
  paymentIntentId: string;
  internalReference: string;
  packageName: string;
  expectedAmount: string;
  currencyCode: string;
  statusToken: string;
  claimToken: string;
  claimIdempotencyKey: string;
  savedAt: number;
}

const PESAPAL_HANDOFF_TTL_MS = 60 * 60 * 1000;

function pesapalHandoffKey(tenantSlug: string): string {
  return `wiflow_pesapal_checkout:${tenantSlug}`;
}

function savePesapalHandoff(handoff: StoredPesapalHandoff): void {
  try {
    if (typeof window !== "undefined" && window.sessionStorage) {
      window.sessionStorage.setItem(
        pesapalHandoffKey(handoff.tenantSlug),
        JSON.stringify(handoff),
      );
    }
  } catch {
    // Ignore storage quota/private-mode restrictions; return page degrades gracefully.
  }
}

function loadPesapalHandoff(tenantSlug: string): StoredPesapalHandoff | null {
  try {
    if (typeof window === "undefined" || !window.sessionStorage) return null;
    const raw = window.sessionStorage.getItem(pesapalHandoffKey(tenantSlug));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredPesapalHandoff>;
    if (
      parsed.tenantSlug !== tenantSlug ||
      typeof parsed.paymentIntentId !== "string" ||
      typeof parsed.statusToken !== "string" ||
      typeof parsed.claimToken !== "string" ||
      typeof parsed.claimIdempotencyKey !== "string" ||
      typeof parsed.savedAt !== "number"
    ) {
      return null;
    }
    if (Date.now() - parsed.savedAt > PESAPAL_HANDOFF_TTL_MS) {
      clearPesapalHandoff(tenantSlug);
      return null;
    }
    return parsed as StoredPesapalHandoff;
  } catch {
    return null;
  }
}

function clearPesapalHandoff(tenantSlug: string): void {
  try {
    if (typeof window !== "undefined" && window.sessionStorage) {
      window.sessionStorage.removeItem(pesapalHandoffKey(tenantSlug));
    }
  } catch {
    // Ignore storage restrictions.
  }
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

function getPackageSpecPills(pkg: PublicPortalPackage): string[] {
  const pills: string[] = [
    formatValidity(pkg.validity_minutes),
    `↓ ${formatSpeed(pkg.download_kbps)} / ↑ ${formatSpeed(pkg.upload_kbps)}`,
  ];
  if (pkg.is_unlimited) {
    pills.push("Unlimited (FUP)");
  } else if (pkg.data_allowance_mb) {
    pills.push(
      pkg.data_allowance_mb >= 1024
        ? `${(pkg.data_allowance_mb / 1024).toFixed(1)} GB`
        : `${pkg.data_allowance_mb} MB`,
    );
  }
  if (pkg.concurrent_session_limit > 0) {
    pills.push(
      `${pkg.concurrent_session_limit} ${pkg.concurrent_session_limit === 1 ? "device" : "devices"}`,
    );
  }
  return pills;
}

function progressStepIndex(portalStatus: string, phase: PurchasePhase): number {
  if (phase === "CLAIMED_HANDOFF" || phase === "ALREADY_CLAIMED") return 3;
  if (phase === "CLAIMING" || phase === "CLAIM_RETRYABLE" || portalStatus === "ACTIVE") return 3;
  if (portalStatus === "PROVISIONING") return 2;
  if (portalStatus === "CONFIRMED") return 1;
  return 0;
}

function getProgressSteps(provider: PaymentMethod): readonly [string, string, string, string] {
  return [
    provider === "PESAPAL" ? "Pesapal Checkout" : "M-Pesa Prompt",
    "Payment Verified",
    "Activating Wi-Fi",
    "Connecting",
  ] as const;
}

export default function CaptivePortalClient({
  config,
  linkLoginOnly,
  macAddress,
  dstUrl,
  routerError,
  pesapalReturn = false,
  pesapalCancelled = false,
  pesapalIntentId = null,
  onNavigateToCheckout,
  pollIntervalMs = 2500,
  maxPollAttempts = 360,
  maxConsecutivePollErrors = 5,
}: {
  config: PublicPortalConfig;
  linkLoginOnly: string | null;
  macAddress: string | null;
  dstUrl: string | null;
  routerError: string | null;
  pesapalReturn?: boolean;
  pesapalCancelled?: boolean;
  pesapalIntentId?: string | null;
  onNavigateToCheckout?: (url: string) => void;
  pollIntervalMs?: number;
  maxPollAttempts?: number;
  maxConsecutivePollErrors?: number;
}) {
  const hasPackages = config.packages.length > 0;
  const mpesaAvailable = config.mpesa_enabled !== false;
  const pesapalAvailable = config.pesapal_enabled === true;
  const defaultMethod: PaymentMethod = mpesaAvailable
    ? "MPESA"
    : pesapalAvailable
      ? "PESAPAL"
      : "MPESA";
  const [activeTab, setActiveTab] = useState<PortalTab>(hasPackages ? "mpesa" : "voucher");
  const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>(defaultMethod);

  // Voucher state
  const [code, setCode] = useState("");
  const [voucherPhone, setVoucherPhone] = useState("");
  const [voucherLoading, setVoucherLoading] = useState(false);
  const [redeemed, setRedeemed] = useState<VoucherRedeemResponse | null>(null);

  // Package checkout state (M-Pesa & Pesapal)
  const [selectedPackageId, setSelectedPackageId] = useState<string>(
    config.packages[0]?.id ?? "",
  );
  const [mpesaPhone, setMpesaPhone] = useState("");
  const [pesapalPhone, setPesapalPhone] = useState("");
  const [pesapalEmail, setPesapalEmail] = useState("");
  const [stkSubmitting, setStkSubmitting] = useState(false);
  const [pesapalSubmitting, setPesapalSubmitting] = useState(false);
  const [purchase, setPurchase] = useState<PurchaseSession | null>(null);
  const [pollRestartNonce, setPollRestartNonce] = useState(0);

  // Shared error banner & UI polish state
  const [error, setError] = useState<string | null>(routerError);
  const [logoFailed, setLogoFailed] = useState(false);
  const [copiedRef, setCopiedRef] = useState(false);
  const [showScrollTop, setShowScrollTop] = useState(false);
  const checkoutSectionRef = useRef<HTMLDivElement | null>(null);

  // Stable Idempotency-Keys per logical checkout attempt
  const stkIdempotencyRef = useRef<{ signature: string; key: string } | null>(null);
  const pesapalIdempotencyRef = useRef<{ signature: string; key: string } | null>(null);
  const pesapalReturnHandledRef = useRef(false);
  const mountedRef = useRef(true);
  const sessionGenRef = useRef(0);
  const pollTimerRef = useRef<number | null>(null);
  const pollAbortRef = useRef<AbortController | null>(null);
  const claimAbortRef = useRef<AbortController | null>(null);
  const pollInFlightRef = useRef(false);
  const claimInFlightRef = useRef(false);
  const pollAttemptsRef = useRef(0);
  const consecutivePollErrorsRef = useRef(0);
  const prevTenantSlugRef = useRef(config.tenant_slug);

  const safeLoginUrl = isSafeHotspotLoginUrl(linkLoginOnly) ? linkLoginOnly : null;
  const safeLogoUrl = isSafeImageUrl(config.logo_url) ? config.logo_url : null;
  const safeMacAddress = sanitizeMacAddress(macAddress);
  const brandColor = sanitizeHexColor(config.primary_color, "#0284C7");
  const selectedPackage =
    config.packages.find((pkg) => pkg.id === selectedPackageId) ?? config.packages[0] ?? null;

  const abortActiveRequests = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
    if (pollAbortRef.current) {
      pollAbortRef.current.abort();
      pollAbortRef.current = null;
    }
    if (claimAbortRef.current) {
      claimAbortRef.current.abort();
      claimAbortRef.current = null;
    }
    pollInFlightRef.current = false;
    claimInFlightRef.current = false;
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      sessionGenRef.current += 1;
      abortActiveRequests();
    };
  }, [abortActiveRequests]);

  // Defense-in-depth reset if tenant_slug changes without remounting.
  useEffect(() => {
    if (prevTenantSlugRef.current !== config.tenant_slug) {
      prevTenantSlugRef.current = config.tenant_slug;
      sessionGenRef.current += 1;
      abortActiveRequests();
      stkIdempotencyRef.current = null;
      pesapalIdempotencyRef.current = null;
      pesapalReturnHandledRef.current = false;
      pollAttemptsRef.current = 0;
      consecutivePollErrorsRef.current = 0;
      setLogoFailed(false);
      setPurchase(null);
      setRedeemed(null);
      setSelectedPackageId(config.packages[0]?.id ?? "");
      setActiveTab(config.packages.length > 0 ? "mpesa" : "voucher");
      setPaymentMethod(defaultMethod);
      setError(routerError);
    }
  }, [abortActiveRequests, config.packages, config.tenant_slug, defaultMethod, routerError]);

  // Clear ephemeral Pesapal handoff from sessionStorage once a terminal phase is reached.
  useEffect(() => {
    if (
      purchase &&
      purchase.provider === "PESAPAL" &&
      (purchase.phase === "CLAIMED_HANDOFF" ||
        purchase.phase === "ALREADY_CLAIMED" ||
        purchase.phase === "FAILED" ||
        purchase.phase === "TOKEN_EXPIRED" ||
        purchase.phase === "RECONCILIATION_REQUIRED")
    ) {
      clearPesapalHandoff(config.tenant_slug);
    }
  }, [config.tenant_slug, purchase]);

  // Resume authoritative polling when returning from Pesapal hosted checkout.
  // Never trusts browser query parameters as payment confirmation.
  useEffect(() => {
    if ((!pesapalReturn && !pesapalCancelled) || pesapalReturnHandledRef.current) {
      return;
    }
    pesapalReturnHandledRef.current = true;

    const stored = loadPesapalHandoff(config.tenant_slug);
    if (!stored || (pesapalIntentId && stored.paymentIntentId !== pesapalIntentId)) {
      setPurchase({
        provider: "PESAPAL",
        phase: "REPLAY_WITHOUT_TOKENS",
        paymentIntentId: pesapalIntentId || "",
        internalReference: pesapalIntentId ? pesapalIntentId.slice(0, 12) : "Unavailable",
        packageName: "Pesapal Wi-Fi Package",
        expectedAmount: "",
        currencyCode: config.currency_code,
        statusToken: null,
        claimToken: null,
        claimIdempotencyKey: generateOpaqueIdempotencyKey("claim"),
        portalStatus: "PENDING",
        statusMessage: pesapalCancelled
          ? "You returned from Pesapal checkout, but this browser tab no longer has the active session tokens. If you completed payment, contact support with your Pesapal receipt."
          : "We could not restore your checkout session in this browser tab. Payments are verified server-side; if you were charged, contact support before paying again.",
        pollWarning: null,
        claimedCredentials: null,
      });
      return;
    }

    sessionGenRef.current += 1;
    pollAttemptsRef.current = 0;
    consecutivePollErrorsRef.current = 0;
    setActiveTab("mpesa");
    setPaymentMethod("PESAPAL");
    setPurchase({
      provider: "PESAPAL",
      phase: "POLLING",
      paymentIntentId: stored.paymentIntentId,
      internalReference: stored.internalReference,
      packageName: stored.packageName,
      expectedAmount: stored.expectedAmount,
      currencyCode: stored.currencyCode,
      statusToken: stored.statusToken,
      claimToken: stored.claimToken,
      claimIdempotencyKey: stored.claimIdempotencyKey,
      portalStatus: "PENDING",
      statusMessage: pesapalCancelled
        ? "You returned from Pesapal checkout before completion. Checking authoritative payment status with Pesapal..."
        : "Returned from Pesapal. Checking authoritative payment verification status...",
      pollWarning: null,
      claimedCredentials: null,
    });
  }, [config.currency_code, config.tenant_slug, pesapalCancelled, pesapalIntentId, pesapalReturn]);

  const executeClaim = useCallback(
    async (
      sessionSnapshot: {
        paymentIntentId: string;
        claimToken: string;
        claimIdempotencyKey: string;
      },
      expectedGen: number,
    ) => {
      if (claimInFlightRef.current || expectedGen !== sessionGenRef.current) return;
      claimInFlightRef.current = true;

      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      if (pollAbortRef.current) {
        pollAbortRef.current.abort();
        pollAbortRef.current = null;
      }

      const controller = new AbortController();
      claimAbortRef.current = controller;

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
          controller.signal,
        );
        if (!mountedRef.current || expectedGen !== sessionGenRef.current) return;

        // Avoid retaining plaintext hotspot_password in state if no trusted router URL exists.
        const sanitizedClaimed: PortalCredentialClaimResponse = safeLoginUrl
          ? claimed
          : { ...claimed, hotspot_password: "" };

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
                statusMessage: sanitizedClaimed.message,
                claimedCredentials: sanitizedClaimed,
              }
            : prev,
        );
      } catch (err) {
        if (
          !mountedRef.current ||
          expectedGen !== sessionGenRef.current ||
          controller.signal.aborted
        ) {
          return;
        }

        if (err instanceof PortalApiError) {
          if (err.status === 409 && err.code === "CREDENTIALS_NOT_READY") {
            // Backend reports provisioning is not ready yet; resume polling cleanly.
            setPurchase((prev) =>
              prev
                ? {
                    ...prev,
                    phase: "POLLING",
                    statusMessage: "Finalizing Wi-Fi activation...",
                  }
                : prev,
            );
            setPollRestartNonce((n) => n + 1);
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
        if (claimAbortRef.current === controller) {
          claimAbortRef.current = null;
        }
        claimInFlightRef.current = false;
      }
    },
    [config.tenant_slug, safeLoginUrl],
  );

  const pollOnce = useCallback(
    async (
      paymentIntentId: string,
      statusToken: string,
      claimToken: string | null,
      claimIdempotencyKey: string,
      expectedGen: number,
    ): Promise<{ continuePolling: boolean; nextDelayMs: number }> => {
      if (pollInFlightRef.current || expectedGen !== sessionGenRef.current) {
        return { continuePolling: false, nextDelayMs: pollIntervalMs };
      }

      if (pollAttemptsRef.current >= maxPollAttempts) {
        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                phase: "POLL_PAUSED",
                pollWarning: null,
                statusMessage:
                  prev.provider === "PESAPAL"
                    ? "Automatic status checks paused after waiting. Tap Check Status Now if you completed your Pesapal payment."
                    : "Automatic status checks paused after waiting. Tap Check Status Now if you completed M-Pesa payment.",
              }
            : prev,
        );
        return { continuePolling: false, nextDelayMs: pollIntervalMs };
      }

      pollInFlightRef.current = true;
      pollAttemptsRef.current += 1;
      const controller = new AbortController();
      pollAbortRef.current = controller;

      try {
        const res: PortalPaymentStatusResponse = await fetchPortalPaymentStatus(
          config.tenant_slug,
          paymentIntentId,
          statusToken,
          controller.signal,
        );
        if (!mountedRef.current || expectedGen !== sessionGenRef.current) {
          return { continuePolling: false, nextDelayMs: pollIntervalMs };
        }

        consecutivePollErrorsRef.current = 0;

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
          return { continuePolling: false, nextDelayMs: pollIntervalMs };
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
          return { continuePolling: false, nextDelayMs: pollIntervalMs };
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
            return { continuePolling: false, nextDelayMs: pollIntervalMs };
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
            void executeClaim(
              {
                paymentIntentId,
                claimToken,
                claimIdempotencyKey,
              },
              expectedGen,
            );
            return { continuePolling: false, nextDelayMs: pollIntervalMs };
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
        return { continuePolling: true, nextDelayMs: pollIntervalMs };
      } catch (err) {
        if (
          !mountedRef.current ||
          expectedGen !== sessionGenRef.current ||
          controller.signal.aborted
        ) {
          return { continuePolling: false, nextDelayMs: pollIntervalMs };
        }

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
                    prev.provider === "PESAPAL"
                      ? "Your payment status session expired. If you already paid via Pesapal, contact support with your reference."
                      : "Your payment status session expired. If you already paid via M-Pesa, contact support with your reference.",
                }
              : prev,
          );
          return { continuePolling: false, nextDelayMs: pollIntervalMs };
        }

        consecutivePollErrorsRef.current += 1;
        if (consecutivePollErrorsRef.current >= maxConsecutivePollErrors) {
          setPurchase((prev) =>
            prev
              ? {
                  ...prev,
                  phase: "POLL_PAUSED",
                  pollWarning: null,
                  statusMessage:
                    "Unable to reach the portal server after multiple attempts. Tap Check Status Now when your connection stabilizes.",
                }
              : prev,
          );
          return { continuePolling: false, nextDelayMs: pollIntervalMs };
        }

        const backoffDelay = Math.min(
          pollIntervalMs * 2 ** (consecutivePollErrorsRef.current - 1),
          15000,
        );
        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                pollWarning: "Temporary network interruption — retrying status check...",
              }
            : prev,
        );
        return { continuePolling: true, nextDelayMs: backoffDelay };
      } finally {
        if (pollAbortRef.current === controller) {
          pollAbortRef.current = null;
        }
        pollInFlightRef.current = false;
      }
    },
    [
      config.tenant_slug,
      executeClaim,
      maxConsecutivePollErrors,
      maxPollAttempts,
      pollIntervalMs,
    ],
  );

  const pollingPhase = purchase?.phase ?? null;
  const pollingIntentId = purchase?.paymentIntentId ?? null;
  const pollingStatusToken = purchase?.statusToken ?? null;
  const pollingClaimToken = purchase?.claimToken ?? null;
  const pollingClaimKey = purchase?.claimIdempotencyKey ?? null;

  // Bounded sequential polling loop while purchase.phase === "POLLING"
  useEffect(() => {
    if (
      pollingPhase !== "POLLING" ||
      !pollingIntentId ||
      !pollingStatusToken ||
      !pollingClaimKey
    ) {
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
      return;
    }

    let cancelled = false;
    const expectedGen = sessionGenRef.current;

    const scheduleNext = (delayMs: number) => {
      if (cancelled || !mountedRef.current || expectedGen !== sessionGenRef.current) return;
      pollTimerRef.current = window.setTimeout(async () => {
        if (cancelled || !mountedRef.current || expectedGen !== sessionGenRef.current) return;
        const { continuePolling, nextDelayMs } = await pollOnce(
          pollingIntentId,
          pollingStatusToken,
          pollingClaimToken,
          pollingClaimKey,
          expectedGen,
        );
        if (
          continuePolling &&
          !cancelled &&
          mountedRef.current &&
          expectedGen === sessionGenRef.current
        ) {
          scheduleNext(nextDelayMs);
        }
      }, delayMs);
    };

    scheduleNext(pollIntervalMs);

    return () => {
      cancelled = true;
      if (pollTimerRef.current !== null) {
        window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
  }, [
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
    sessionGenRef.current += 1;
    abortActiveRequests();
    stkIdempotencyRef.current = null;
    pesapalIdempotencyRef.current = null;
    clearPesapalHandoff(config.tenant_slug);
    pollAttemptsRef.current = 0;
    consecutivePollErrorsRef.current = 0;
    setPurchase(null);
    setError(null);
  }

  async function handlePesapalSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (pesapalSubmitting || !pesapalAvailable) return;
    setError(null);

    if (!selectedPackage) {
      setError("Please select an internet package first.");
      return;
    }

    const rawPhone = pesapalPhone.trim();
    const rawEmail = pesapalEmail.trim();
    const normalizedPhone = rawPhone ? normalizePhoneToE164(rawPhone) : null;
    const normalizedEmail = rawEmail ? normalizeBillingEmail(rawEmail) : null;

    if (rawPhone && !normalizedPhone) {
      setError("Enter a valid mobile number (e.g. 0712345678 or +254712345678).");
      return;
    }
    if (rawEmail && !normalizedEmail) {
      setError("Enter a valid email address (e.g. name@example.com).");
      return;
    }
    if (!normalizedPhone && !normalizedEmail) {
      setError("Provide your phone number or email address to continue to Pesapal.");
      return;
    }

    const signature = `${selectedPackage.id}|${normalizedPhone || ""}|${normalizedEmail || ""}|${safeMacAddress || ""}`;
    if (!pesapalIdempotencyRef.current || pesapalIdempotencyRef.current.signature !== signature) {
      pesapalIdempotencyRef.current = {
        signature,
        key: generateOpaqueIdempotencyKey("pesapal"),
      };
    }
    const idempotencyKey = pesapalIdempotencyRef.current.key;

    sessionGenRef.current += 1;
    const expectedGen = sessionGenRef.current;
    pollAttemptsRef.current = 0;
    consecutivePollErrorsRef.current = 0;

    setPesapalSubmitting(true);
    try {
      const safeDst = dstUrl && isSafeRedirectUrl(dstUrl) ? dstUrl : null;
      const res = await initiatePortalPesapalCheckout(
        config.tenant_slug,
        {
          internet_package_id: selectedPackage.id,
          payer_phone_e164: normalizedPhone,
          payer_email: normalizedEmail,
          mac_address: safeMacAddress,
          link_login_only: safeLoginUrl,
          dst_url: safeDst,
        },
        idempotencyKey,
      );
      if (!mountedRef.current || expectedGen !== sessionGenRef.current) return;

      const claimIdempotencyKey = generateOpaqueIdempotencyKey("claim");

      if (res.status === "RECONCILIATION_REQUIRED" || res.ambiguous) {
        setPurchase({
          provider: "PESAPAL",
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

      if (!res.accepted || res.status === "FAILED" || res.status === "EXPIRED") {
        pesapalIdempotencyRef.current = null;
        setPurchase({
          provider: "PESAPAL",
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
        setPurchase({
          provider: "PESAPAL",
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
            "This Pesapal checkout was already started. Complete payment in your open checkout tab or contact support with your reference.",
          pollWarning: null,
          claimedCredentials: null,
        });
        return;
      }

      if (!isSafePesapalRedirectUrl(res.redirect_url)) {
        setError(
          "The payment redirect URL could not be verified as an official Pesapal checkout page. Please contact hotspot support.",
        );
        return;
      }

      savePesapalHandoff({
        tenantSlug: config.tenant_slug,
        paymentIntentId: res.payment_intent_id,
        internalReference: res.internal_reference,
        packageName: res.package_name,
        expectedAmount: res.expected_amount,
        currencyCode: res.currency_code,
        statusToken: res.status_token,
        claimToken: res.claim_token,
        claimIdempotencyKey,
        savedAt: Date.now(),
      });

      setPurchase({
        provider: "PESAPAL",
        phase: "REDIRECTING",
        paymentIntentId: res.payment_intent_id,
        internalReference: res.internal_reference,
        packageName: res.package_name,
        expectedAmount: res.expected_amount,
        currencyCode: res.currency_code,
        statusToken: res.status_token,
        claimToken: res.claim_token,
        claimIdempotencyKey,
        portalStatus: "PENDING",
        statusMessage: "Redirecting to Pesapal secure hosted checkout...",
        pollWarning: null,
        redirectUrl: res.redirect_url,
        claimedCredentials: null,
      });

      try {
        if (onNavigateToCheckout) {
          onNavigateToCheckout(res.redirect_url!);
        } else {
          window.location.assign(res.redirect_url!);
        }
      } catch {
        setPurchase((prev) =>
          prev
            ? {
                ...prev,
                phase: "REDIRECTING",
                pollWarning:
                  "Automatic redirect was blocked by your browser. Tap Continue to Pesapal Checkout below.",
              }
            : prev,
        );
      }
    } catch (err) {
      if (!mountedRef.current || expectedGen !== sessionGenRef.current) return;
      if (err instanceof PortalApiError) {
        setError(err.message);
      } else {
        setError(
          "Network error while starting Pesapal checkout. Tap Continue to Pesapal again to safely retry.",
        );
      }
    } finally {
      if (mountedRef.current) {
        setPesapalSubmitting(false);
      }
    }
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

    const signature = `${selectedPackage.id}|${normalizedPhone}|${safeMacAddress || ""}`;
    if (!stkIdempotencyRef.current || stkIdempotencyRef.current.signature !== signature) {
      stkIdempotencyRef.current = {
        signature,
        key: generateOpaqueIdempotencyKey("stk"),
      };
    }
    const idempotencyKey = stkIdempotencyRef.current.key;

    sessionGenRef.current += 1;
    const expectedGen = sessionGenRef.current;
    pollAttemptsRef.current = 0;
    consecutivePollErrorsRef.current = 0;

    setStkSubmitting(true);
    try {
      const res = await initiatePortalStkPush(
        config.tenant_slug,
        {
          internet_package_id: selectedPackage.id,
          payer_phone_e164: normalizedPhone,
          mac_address: safeMacAddress,
        },
        idempotencyKey,
      );
      if (!mountedRef.current || expectedGen !== sessionGenRef.current) return;

      const claimIdempotencyKey = generateOpaqueIdempotencyKey("claim");

      if (res.status === "RECONCILIATION_REQUIRED") {
        setPurchase({
          provider: "MPESA",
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
          provider: "MPESA",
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
          provider: "MPESA",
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
            "This payment request was already submitted, so automatic status tracking cannot be resumed in this browser session.",
          pollWarning: null,
          claimedCredentials: null,
        });
        return;
      }

      setPurchase({
        provider: "MPESA",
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
      if (!mountedRef.current || expectedGen !== sessionGenRef.current) return;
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
    if (
      !purchase ||
      (purchase.phase !== "POLLING" && purchase.phase !== "POLL_PAUSED") ||
      !purchase.statusToken ||
      pollInFlightRef.current
    ) {
      return;
    }

    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }

    // Reset consecutive error count & grant additional poll budget on explicit user check
    consecutivePollErrorsRef.current = 0;
    if (pollAttemptsRef.current >= maxPollAttempts) {
      pollAttemptsRef.current = Math.max(0, maxPollAttempts - 20);
    }

    const expectedGen = sessionGenRef.current;
    if (purchase.phase === "POLL_PAUSED") {
      setPurchase((prev) =>
        prev
          ? {
              ...prev,
              pollWarning: null,
              statusMessage: "Checking payment status...",
            }
          : prev,
      );
    }

    const { continuePolling } = await pollOnce(
      purchase.paymentIntentId,
      purchase.statusToken,
      purchase.claimToken,
      purchase.claimIdempotencyKey,
      expectedGen,
    );
    if (continuePolling && mountedRef.current && expectedGen === sessionGenRef.current) {
      setPurchase((prev) =>
        prev && prev.phase === "POLL_PAUSED" ? { ...prev, phase: "POLLING" } : prev,
      );
      setPollRestartNonce((n) => n + 1);
    }
  }

  async function handleRetryClaim() {
    if (!purchase || purchase.phase !== "CLAIM_RETRYABLE" || !purchase.claimToken) return;
    await executeClaim(
      {
        paymentIntentId: purchase.paymentIntentId,
        claimToken: purchase.claimToken,
        claimIdempotencyKey: purchase.claimIdempotencyKey,
      },
      sessionGenRef.current,
    );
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
        mac_address: safeMacAddress,
      });
      if (!mountedRef.current) return;
      setRedeemed(safeLoginUrl ? data : { ...data, hotspot_password: "" });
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
  const safeTelHref = buildSafeTelHref(config.support_phone_e164);
  const safeWhatsAppHref = buildSafeWhatsAppHref(config.support_phone_e164);
  const brandInitials = (config.brand_name || "WF").trim().slice(0, 2).toUpperCase();

  useEffect(() => {
    if (typeof window === "undefined") return;
    function onScroll() {
      setShowScrollTop(window.scrollY > 240);
    }
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  function scrollToElement(el: HTMLElement | null) {
    if (!el || typeof el.scrollIntoView !== "function") return;
    const prefersReduced =
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    el.scrollIntoView({ behavior: prefersReduced ? "auto" : "smooth", block: "nearest" });
  }

  function handleScrollTop() {
    if (typeof window === "undefined" || typeof window.scrollTo !== "function") return;
    const prefersReduced =
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    window.scrollTo({ top: 0, behavior: prefersReduced ? "auto" : "smooth" });
  }

  async function handleCopyReference(refCode: string) {
    if (!refCode || typeof navigator === "undefined" || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(refCode);
      setCopiedRef(true);
      window.setTimeout(() => setCopiedRef(false), 2500);
    } catch {
      // Clipboard unavailable; ignore gracefully.
    }
  }

  return (
    <div className="min-h-screen bg-slate-50">
      {/* Compact Sticky ISP Header */}
      <header
        className="sticky top-0 z-30 border-b border-black/10 text-white shadow-xs"
        style={{ backgroundColor: brandColor }}
      >
        <div className="mx-auto max-w-md px-3.5 py-2.5 sm:max-w-2xl sm:px-4">
          <div className="flex items-center justify-between gap-2.5">
            <div className="flex min-w-0 items-center gap-2.5">
              {safeLogoUrl && !logoFailed ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  src={safeLogoUrl}
                  alt={`${config.brand_name} logo`}
                  referrerPolicy="no-referrer"
                  onError={() => setLogoFailed(true)}
                  className="h-9 w-9 shrink-0 rounded-lg bg-white/95 object-contain p-1"
                />
              ) : (
                <span
                  aria-hidden="true"
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/20 text-xs font-bold tracking-wider text-white"
                >
                  {brandInitials}
                </span>
              )}
              <div className="min-w-0">
                <h1 className="truncate text-base font-semibold leading-tight sm:text-lg">
                  {config.brand_name}
                </h1>
                {safeMacAddress && (
                  <p className="truncate font-mono text-[10px] text-white/85">
                    Device {safeMacAddress}
                  </p>
                )}
              </div>
            </div>

            {(safeTelHref || safeWhatsAppHref) && (
              <nav aria-label="Support contact actions" className="flex shrink-0 items-center gap-1.5">
                {safeTelHref && (
                  <a
                    href={safeTelHref}
                    aria-label={`Call support at ${config.support_phone_e164}`}
                    className="inline-flex min-h-[44px] items-center gap-1 rounded-lg bg-white/15 px-2.5 py-1.5 text-xs font-semibold text-white transition hover:bg-white/25"
                  >
                    <span aria-hidden="true">📞</span>
                    <span>Call</span>
                  </a>
                )}
                {safeWhatsAppHref && (
                  <a
                    href={safeWhatsAppHref}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`WhatsApp support at ${config.support_phone_e164}`}
                    className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-1 rounded-lg bg-white/15 px-2.5 py-1.5 text-xs font-semibold text-white transition hover:bg-white/25"
                  >
                    <span aria-hidden="true">💬</span>
                    <span className="hidden sm:inline">WhatsApp</span>
                  </a>
                )}
              </nav>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto flex min-h-[calc(100vh-56px)] max-w-md flex-col px-3.5 pb-16 pt-3.5 sm:max-w-2xl sm:px-4">
        <p className="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-xs leading-relaxed text-slate-700 shadow-2xs">
          {config.portal_welcome_message || "Fast, reliable Wi-Fi access. Select a package below to get online."}
        </p>

      {error && (
        <div
          id="portal-error-alert"
          role="alert"
          className="mt-4 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-800"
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
            className={`min-h-[44px] rounded-lg px-3 py-2 text-xs font-semibold transition ${
              activeTab === "mpesa"
                ? "bg-white text-slate-900 shadow-xs"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            {pesapalAvailable ? "Buy Wi-Fi Package" : "Buy with M-Pesa"}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "voucher"}
            onClick={() => {
              setActiveTab("voucher");
              setError(null);
            }}
            className={`min-h-[44px] rounded-lg px-3 py-2 text-xs font-semibold transition ${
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
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-600">
                <span>
                  {purchase.currencyCode} {purchase.expectedAmount} · Ref{" "}
                  <span className="font-mono font-medium text-slate-800">
                    {purchase.internalReference}
                  </span>
                </span>
                {purchase.internalReference && purchase.internalReference !== "Unavailable" && (
                  <button
                    type="button"
                    onClick={() => void handleCopyReference(purchase.internalReference)}
                    aria-label="Copy payment reference"
                    className="rounded border border-slate-300 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium text-slate-700 hover:bg-slate-100"
                  >
                    {copiedRef ? "Copied" : "Copy Ref"}
                  </button>
                )}
              </div>
              {copiedRef && (
                <p role="status" className="sr-only">
                  Payment reference copied to clipboard.
                </p>
              )}
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                purchase.phase === "FAILED"
                  ? "bg-rose-100 text-rose-700"
                  : purchase.phase === "RECONCILIATION_REQUIRED" ||
                      purchase.phase === "TOKEN_EXPIRED" ||
                      purchase.phase === "REPLAY_WITHOUT_TOKENS" ||
                      purchase.phase === "POLL_PAUSED"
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
          {(purchase.phase === "REDIRECTING" ||
            purchase.phase === "POLLING" ||
            purchase.phase === "POLL_PAUSED" ||
            purchase.phase === "CLAIMING" ||
            purchase.phase === "CLAIM_RETRYABLE") && (
            <ol aria-label="Payment progress" className="mt-4 grid grid-cols-4 gap-1.5">
              {getProgressSteps(purchase.provider).map((label, idx) => {
                const currentIdx = progressStepIndex(purchase.portalStatus, purchase.phase);
                const done = idx < currentIdx;
                const active = idx === currentIdx;
                return (
                  <li
                    key={label}
                    aria-current={active ? "step" : undefined}
                    className="text-center"
                  >
                    <div
                      className={`mx-auto h-1.5 w-full rounded-full ${
                        done
                          ? "bg-emerald-500"
                          : active
                            ? purchase.phase === "POLL_PAUSED"
                              ? "bg-amber-500"
                              : "animate-pulse bg-sky-500"
                            : "bg-slate-200"
                      }`}
                    />
                    <span
                      className={`mt-1 block text-[10px] leading-tight ${
                        done || active ? "font-semibold text-slate-800" : "text-slate-500"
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

          {(purchase.phase === "RECONCILIATION_REQUIRED" ||
            purchase.phase === "REPLAY_WITHOUT_TOKENS") && (
            <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              <p className="font-semibold">Do not pay again yet.</p>
              <p className="mt-1">
                {purchase.provider === "PESAPAL"
                  ? "Check your Pesapal confirmation receipt or bank/mobile-money SMS. If money was deducted, share reference "
                  : "Check your phone for an M-Pesa prompt or confirmation SMS. If money was deducted, share reference "}
                <span className="font-mono font-semibold">{purchase.internalReference}</span> with
                hotspot support{supportLine ? ` (${supportLine})` : ""}.
              </p>
            </div>
          )}

          {(purchase.phase === "TOKEN_EXPIRED" || purchase.phase === "ALREADY_CLAIMED") &&
            supportLine && (
              <p className="mt-3 text-xs text-slate-600">
                Need help? Contact support at <span className="font-medium">{supportLine}</span>{" "}
                with reference{" "}
                <span className="font-mono font-semibold">{purchase.internalReference}</span>.
              </p>
            )}

          <div className="mt-4 flex flex-col gap-2">
            {purchase.phase === "REDIRECTING" &&
              purchase.redirectUrl &&
              isSafePesapalRedirectUrl(purchase.redirectUrl) && (
                <a
                  href={purchase.redirectUrl}
                  rel="noopener noreferrer"
                  style={{ backgroundColor: brandColor }}
                  className="w-full rounded-lg px-4 py-2.5 text-center text-sm font-semibold text-white"
                >
                  Continue to Pesapal Checkout
                </a>
              )}

            {(purchase.phase === "POLLING" || purchase.phase === "POLL_PAUSED") && (
              <button
                type="button"
                onClick={handleManualStatusCheck}
                className={`w-full rounded-lg px-4 py-2 text-xs font-medium ${
                  purchase.phase === "POLL_PAUSED"
                    ? "text-white"
                    : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                }`}
                style={
                  purchase.phase === "POLL_PAUSED" ? { backgroundColor: brandColor } : undefined
                }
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
              purchase.phase === "TOKEN_EXPIRED" ||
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

            {(purchase.phase === "RECONCILIATION_REQUIRED" ||
              purchase.phase === "REPLAY_WITHOUT_TOKENS") && (
              <button
                type="button"
                onClick={handleResetPurchase}
                className="w-full rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                {purchase.provider === "PESAPAL"
                  ? "Start New Purchase (Only if No Pesapal Payment Was Made)"
                  : "Start New Purchase (Only if No M-Pesa Payment Was Made)"}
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
              <div
                role="radiogroup"
                aria-label="Wi-Fi packages"
                className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-3"
              >
                {config.packages.map((pkg) => {
                  const isSelected = selectedPackage?.id === pkg.id;
                  const specPills = getPackageSpecPills(pkg);
                  return (
                    <button
                      key={pkg.id}
                      type="button"
                      role="radio"
                      aria-checked={isSelected}
                      onClick={() => {
                        setSelectedPackageId(pkg.id);
                        setError(null);
                        scrollToElement(checkoutSectionRef.current);
                      }}
                      className={`flex h-full min-h-[44px] w-full flex-col justify-between rounded-xl border p-3 text-left transition ${
                        isSelected
                          ? "border-sky-600 bg-sky-50/70 ring-1 ring-sky-600"
                          : "border-slate-200 bg-white hover:border-slate-300"
                      }`}
                    >
                      <div>
                        <div className="flex items-start justify-between gap-1">
                          <span className="text-base font-bold leading-tight text-slate-900">
                            {pkg.currency_code} {pkg.price}
                          </span>
                          {isSelected && (
                            <span className="shrink-0 rounded-full bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold text-sky-800">
                              Selected
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs font-semibold leading-snug text-slate-800">
                          {pkg.name}
                        </p>
                      </div>

                      <div className="mt-2.5 border-t border-slate-100 pt-2">
                        <div className="flex flex-wrap gap-1">
                          {specPills.map((pill) => (
                            <span
                              key={pill}
                              className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-700"
                            >
                              {pill}
                            </span>
                          ))}
                        </div>
                        {pkg.description && (
                          <p className="mt-1 line-clamp-2 text-[10px] leading-snug text-slate-500">
                            {pkg.description}
                          </p>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {selectedPackage && (
            <div
              ref={checkoutSectionRef}
              className="scroll-mt-20 rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
            >
              {pesapalAvailable && mpesaAvailable && (
                <div className="mb-4">
                  <p className="text-xs font-semibold text-slate-700">Payment Method</p>
                  <div
                    role="radiogroup"
                    aria-label="Payment method"
                    className="mt-2 grid grid-cols-2 gap-2"
                  >
                    <button
                      type="button"
                      role="radio"
                      aria-checked={paymentMethod === "MPESA"}
                      onClick={() => {
                        setPaymentMethod("MPESA");
                        setError(null);
                      }}
                      className={`min-h-[44px] rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                        paymentMethod === "MPESA"
                          ? "border-sky-600 bg-sky-50 text-sky-900 ring-1 ring-sky-600"
                          : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                      }`}
                    >
                      M-Pesa STK Push
                    </button>
                    <button
                      type="button"
                      role="radio"
                      aria-checked={paymentMethod === "PESAPAL"}
                      onClick={() => {
                        setPaymentMethod("PESAPAL");
                        setError(null);
                      }}
                      className={`min-h-[44px] rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                        paymentMethod === "PESAPAL"
                          ? "border-sky-600 bg-sky-50 text-sky-900 ring-1 ring-sky-600"
                          : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                      }`}
                    >
                      Pesapal
                    </button>
                  </div>
                </div>
              )}

              {!mpesaAvailable && !pesapalAvailable ? (
                <div>
                  <h2 className="text-sm font-semibold text-slate-900">
                    Online Payment Currently Unavailable
                  </h2>
                  <p className="mt-1 text-xs text-slate-600">
                    Online payment methods are not enabled for this hotspot yet. Switch to Redeem
                    Voucher if you have a voucher code, or contact hotspot support.
                  </p>
                </div>
              ) : paymentMethod === "PESAPAL" && pesapalAvailable ? (
                <form onSubmit={handlePesapalSubmit} noValidate>
                  <h2 className="text-sm font-semibold text-slate-900">2. Pay with Pesapal</h2>
                  <p className="mt-1 text-xs text-slate-600">
                    You will be redirected to Pesapal secure hosted checkout for{" "}
                    <span className="font-semibold text-slate-900">
                      {selectedPackage.currency_code} {selectedPackage.price}
                    </span>
                    . Provide your phone number or email address below.
                  </p>

                  <div className="mt-3 space-y-3">
                    <div>
                      <label
                        htmlFor="pesapalPhone"
                        className="block text-xs font-medium text-slate-700"
                      >
                        Phone number (optional if email provided)
                      </label>
                      <input
                        id="pesapalPhone"
                        type="tel"
                        inputMode="tel"
                        autoComplete="tel"
                        placeholder="0712345678 or +254712345678"
                        value={pesapalPhone}
                        onChange={(e) => setPesapalPhone(e.target.value)}
                        disabled={pesapalSubmitting}
                        className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-600 focus-visible:ring-2 focus-visible:ring-sky-600 focus-visible:ring-offset-1"
                      />
                    </div>

                    <div>
                      <label
                        htmlFor="pesapalEmail"
                        className="block text-xs font-medium text-slate-700"
                      >
                        Email address (optional if phone provided)
                      </label>
                      <input
                        id="pesapalEmail"
                        type="email"
                        inputMode="email"
                        autoComplete="email"
                        placeholder="you@example.com"
                        value={pesapalEmail}
                        onChange={(e) => setPesapalEmail(e.target.value)}
                        disabled={pesapalSubmitting}
                        className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-600 focus-visible:ring-2 focus-visible:ring-sky-600 focus-visible:ring-offset-1"
                      />
                    </div>
                  </div>

                  <button
                    type="submit"
                    disabled={pesapalSubmitting}
                    style={{ backgroundColor: brandColor }}
                    className="mt-4 min-h-[44px] w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:opacity-95 disabled:opacity-50"
                  >
                    {pesapalSubmitting
                      ? "Preparing Pesapal checkout..."
                      : `Pay ${selectedPackage.currency_code} ${selectedPackage.price} with Pesapal`}
                  </button>
                </form>
              ) : (
                <form onSubmit={handleMpesaSubmit}>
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
                      className="mt-1 block min-h-[44px] w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-sky-600 focus-visible:ring-2 focus-visible:ring-sky-600 focus-visible:ring-offset-1"
                    />
                  </div>

                  <button
                    type="submit"
                    disabled={stkSubmitting}
                    style={{ backgroundColor: brandColor }}
                    className="mt-4 min-h-[44px] w-full rounded-lg px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition hover:opacity-95 disabled:opacity-50"
                  >
                    {stkSubmitting
                      ? "Sending M-Pesa prompt..."
                      : `Pay ${selectedPackage.currency_code} ${selectedPackage.price} with M-Pesa`}
                  </button>
                </form>
              )}
            </div>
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
              className="min-h-[44px] w-full rounded-lg px-4 py-2.5 text-sm font-medium text-white disabled:opacity-50"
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

      {showScrollTop && (
        <button
          type="button"
          onClick={handleScrollTop}
          aria-label="Scroll to top"
          style={{ backgroundColor: brandColor }}
          className="fixed bottom-4 right-4 z-20 inline-flex min-h-[44px] min-w-[44px] items-center justify-center rounded-full text-sm font-bold text-white shadow-md transition hover:opacity-95"
        >
          ↑
        </button>
      )}
    </div>
  );
}
