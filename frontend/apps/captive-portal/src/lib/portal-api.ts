import type {
  PortalCredentialClaimResponse,
  PortalPaymentStatusResponse,
  PortalPesapalCheckoutRequest,
  PortalPesapalCheckoutResponse,
  PortalStkPushRequest,
  PortalStkPushResponse,
  VoucherRedeemResponse,
} from "@wiflow/types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

const HEX_COLOR_RE = /^#[0-9A-Fa-f]{6}$/;
const MAC_ADDRESS_RE = /^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$/;
const IPV4_RE = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const SIMPLE_EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;
const ALLOWED_PESAPAL_HOSTS = new Set(["cybqa.pesapal.com", "pay.pesapal.com"]);

export class PortalApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.name = "PortalApiError";
    this.status = status;
    this.code = code;
  }
}

function isPrivateOrLinkLocalIpv4(host: string): boolean {
  const match = IPV4_RE.exec(host);
  if (!match) return false;
  const octets = match.slice(1).map((part) => Number(part));
  if (octets.some((n) => Number.isNaN(n) || n < 0 || n > 255)) return false;

  const [a, b] = octets;
  // RFC 1918: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16
  if (a === 10) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  // RFC 6598 (CGNAT): 100.64.0.0/10
  if (a === 100 && b >= 64 && b <= 127) return true;
  // Link-local: 169.254.0.0/16
  if (a === 169 && b === 254) return true;

  return false;
}

function getConfiguredAllowedHotspotHosts(): string[] {
  const raw = process.env.NEXT_PUBLIC_ALLOWED_HOTSPOT_HOSTS || "";
  return raw
    .split(",")
    .map((h) => h.trim().toLowerCase())
    .filter(Boolean);
}

/**
 * Validate MikroTik `link-login-only` target to prevent credential exfiltration to arbitrary
 * external hosts. Permits ONLY http/https URLs without embedded credentials targeting:
 *  - Private/local router IPv4 ranges (RFC 1918, RFC 6598, link-local 169.254/16),
 *  - Explicitly configured `NEXT_PUBLIC_ALLOWED_HOTSPOT_HOSTS` (or `allowedHosts`), or
 *  - Loopback (`localhost` / `127.0.0.1`) outside production.
 */
export function isSafeHotspotLoginUrl(
  rawUrl: string | null,
  allowedHosts?: string[],
): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    if (parsed.username || parsed.password) return false;

    const host = parsed.hostname.toLowerCase();
    if (!host) return false;

    if (isPrivateOrLinkLocalIpv4(host)) return true;

    const allowlist = (allowedHosts ?? getConfiguredAllowedHotspotHosts()).map((h) =>
      h.trim().toLowerCase(),
    );
    if (allowlist.includes(host)) return true;

    if (process.env.NODE_ENV !== "production" && (host === "localhost" || host === "127.0.0.1")) {
      return true;
    }

    return false;
  } catch {
    return false;
  }
}

/** Validate post-login redirect (`dst`) URL: strictly http/https without embedded credentials. */
export function isSafeRedirectUrl(rawUrl: string | null): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    if (parsed.username || parsed.password) return false;
    return true;
  } catch {
    return false;
  }
}

export function isSafeImageUrl(rawUrl: string | null): boolean {
  return isSafeRedirectUrl(rawUrl);
}

/**
 * Defense-in-depth validation for Pesapal hosted checkout redirect URLs.
 * Permits ONLY HTTPS URLs on official Pesapal sandbox (`cybqa.pesapal.com`) or
 * production (`pay.pesapal.com`) hosts without embedded credentials.
 */
export function isSafePesapalRedirectUrl(rawUrl: string | null): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "https:") return false;
    if (parsed.port !== "" && parsed.port !== "443") return false;
    if (parsed.username || parsed.password) return false;
    return ALLOWED_PESAPAL_HOSTS.has(parsed.hostname.toLowerCase());
  } catch {
    return false;
  }
}

export function normalizeBillingEmail(raw: string): string | null {
  const clean = raw.trim().toLowerCase();
  if (!clean || clean.length > 320) return null;
  return SIMPLE_EMAIL_RE.test(clean) ? clean : null;
}

export function sanitizeHexColor(rawColor: string | null | undefined, fallback = "#0284C7"): string {
  if (!rawColor) return fallback;
  const trimmed = rawColor.trim();
  return HEX_COLOR_RE.test(trimmed) ? trimmed : fallback;
}

export function sanitizeMacAddress(rawMac: string | null | undefined): string | null {
  if (!rawMac) return null;
  const trimmed = rawMac.trim().toUpperCase();
  return MAC_ADDRESS_RE.test(trimmed) ? trimmed : null;
}

/**
 * Normalize common mobile number formats (Kenyan 07xx/01xx/254xx or international +E.164)
 * into strict E.164 (`^\+[1-9]\d{6,14}$`). Returns null if invalid.
 */
export function normalizePhoneToE164(raw: string): string | null {
  const compact = raw.replace(/[\s\-()]/g, "").trim();
  if (!compact) return null;

  let candidate = compact;
  if (/^0[17]\d{8}$/.test(compact)) {
    candidate = `+254${compact.slice(1)}`;
  } else if (/^254[17]\d{8}$/.test(compact)) {
    candidate = `+${compact}`;
  } else if (!compact.startsWith("+") && /^[1-9]\d{6,14}$/.test(compact)) {
    candidate = `+${compact}`;
  }

  return /^\+[1-9]\d{6,14}$/.test(candidate) ? candidate : null;
}

/**
 * Build a safe `tel:` href from a tenant-configured E.164 support phone number.
 * Returns null if the number is missing or invalid.
 */
export function buildSafeTelHref(rawPhone: string | null | undefined): string | null {
  if (!rawPhone) return null;
  const e164 = normalizePhoneToE164(rawPhone);
  return e164 ? `tel:${e164}` : null;
}

/**
 * Build a safe WhatsApp `https://wa.me/<digits>` href from a valid E.164 support number.
 * Returns null if the number is missing or invalid.
 */
export function buildSafeWhatsAppHref(rawPhone: string | null | undefined): string | null {
  if (!rawPhone) return null;
  const e164 = normalizePhoneToE164(rawPhone);
  return e164 ? `https://wa.me/${e164.slice(1)}` : null;
}

export function generateOpaqueIdempotencyKey(prefix: string): string {
  if (typeof globalThis.crypto !== "undefined") {
    if (typeof globalThis.crypto.randomUUID === "function") {
      return `${prefix}-${globalThis.crypto.randomUUID()}`;
    }
    if (typeof globalThis.crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      globalThis.crypto.getRandomValues(bytes);
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      return `${prefix}-${hex}`;
    }
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

async function parseErrorResponse(res: Response, fallbackMessage: string): Promise<PortalApiError> {
  try {
    const body = (await res.json()) as {
      detail?: string | { code?: string; message?: string };
    };
    if (typeof body?.detail === "string") {
      return new PortalApiError(body.detail, res.status, `HTTP_${res.status}`);
    }
    const code = body?.detail?.code || `HTTP_${res.status}`;
    const message = body?.detail?.message || fallbackMessage;
    return new PortalApiError(message, res.status, code);
  } catch {
    return new PortalApiError(fallbackMessage, res.status, `HTTP_${res.status}`);
  }
}

export async function redeemPortalVoucher(
  tenantSlug: string,
  payload: { code: string; phone_e164: string | null; mac_address: string | null },
  signal?: AbortSignal,
): Promise<VoucherRedeemResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/vouchers/redeem`,
    {
      method: "POST",
      cache: "no-store",
      signal,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (!res.ok) {
    throw await parseErrorResponse(res, "Unable to redeem voucher.");
  }
  return (await res.json()) as VoucherRedeemResponse;
}

export async function initiatePortalStkPush(
  tenantSlug: string,
  payload: PortalStkPushRequest,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<PortalStkPushResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/stk-push`,
    {
      method: "POST",
      cache: "no-store",
      signal,
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey,
      },
      body: JSON.stringify({
        internet_package_id: payload.internet_package_id,
        payer_phone_e164: payload.payer_phone_e164,
        mac_address: payload.mac_address ?? null,
      }),
    },
  );
  if (!res.ok) {
    throw await parseErrorResponse(res, "Unable to start M-Pesa payment.");
  }
  return (await res.json()) as PortalStkPushResponse;
}

export async function initiatePortalPesapalCheckout(
  tenantSlug: string,
  payload: PortalPesapalCheckoutRequest,
  idempotencyKey: string,
  signal?: AbortSignal,
): Promise<PortalPesapalCheckoutResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/pesapal/checkout`,
    {
      method: "POST",
      cache: "no-store",
      signal,
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idempotencyKey,
      },
      body: JSON.stringify({
        internet_package_id: payload.internet_package_id,
        payer_phone_e164: payload.payer_phone_e164 ?? null,
        payer_email: payload.payer_email ?? null,
        mac_address: payload.mac_address ?? null,
        link_login_only: payload.link_login_only ?? null,
        dst_url: payload.dst_url ?? null,
      }),
    },
  );
  if (!res.ok) {
    throw await parseErrorResponse(res, "Unable to start Pesapal checkout.");
  }
  return (await res.json()) as PortalPesapalCheckoutResponse;
}

export async function fetchPortalPaymentStatus(
  tenantSlug: string,
  paymentIntentId: string,
  statusToken: string,
  signal?: AbortSignal,
): Promise<PortalPaymentStatusResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/intents/${encodeURIComponent(paymentIntentId)}/status`,
    {
      method: "GET",
      cache: "no-store",
      signal,
      headers: {
        "X-Portal-Status-Token": statusToken,
      },
    },
  );
  if (!res.ok) {
    throw await parseErrorResponse(res, "Unable to check payment status.");
  }
  return (await res.json()) as PortalPaymentStatusResponse;
}

export async function claimPortalCredentials(
  tenantSlug: string,
  paymentIntentId: string,
  claimToken: string,
  claimIdempotencyKey: string,
  signal?: AbortSignal,
): Promise<PortalCredentialClaimResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/intents/${encodeURIComponent(paymentIntentId)}/claim-credentials`,
    {
      method: "POST",
      cache: "no-store",
      signal,
      headers: {
        "X-Portal-Claim-Token": claimToken,
        "X-Claim-Idempotency-Key": claimIdempotencyKey,
      },
    },
  );
  if (!res.ok) {
    throw await parseErrorResponse(res, "Unable to claim Wi-Fi credentials.");
  }
  return (await res.json()) as PortalCredentialClaimResponse;
}
