import type {
  PortalCredentialClaimResponse,
  PortalPaymentStatusResponse,
  PortalStkPushRequest,
  PortalStkPushResponse,
  VoucherRedeemResponse,
} from "@wiflow/types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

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

export function isSafeHotspotLoginUrl(rawUrl: string | null): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function isSafeImageUrl(rawUrl: string | null): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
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
): Promise<VoucherRedeemResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/vouchers/redeem`,
    {
      method: "POST",
      cache: "no-store",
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
): Promise<PortalStkPushResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/stk-push`,
    {
      method: "POST",
      cache: "no-store",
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

export async function fetchPortalPaymentStatus(
  tenantSlug: string,
  paymentIntentId: string,
  statusToken: string,
): Promise<PortalPaymentStatusResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/intents/${encodeURIComponent(paymentIntentId)}/status`,
    {
      method: "GET",
      cache: "no-store",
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
): Promise<PortalCredentialClaimResponse> {
  const res = await fetch(
    `${API_BASE}/api/v1/portal/${encodeURIComponent(tenantSlug)}/payments/intents/${encodeURIComponent(paymentIntentId)}/claim-credentials`,
    {
      method: "POST",
      cache: "no-store",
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
