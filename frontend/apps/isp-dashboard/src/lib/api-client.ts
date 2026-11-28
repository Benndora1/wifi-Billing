import type { AuthState } from "@wiflow/types";

const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

const CSRF_COOKIE_NAME = "wiflow_csrf_token";
const STATE_CHANGING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

/**
 * Auth endpoints that must never trigger an automatic 401 refresh-and-retry loop.
 */
const REFRESH_EXCLUDED_PATHS = new Set([
  "/api/v1/auth/login",
  "/api/v1/auth/refresh",
  "/api/v1/auth/logout",
  "/api/v1/auth/register",
  "/api/v1/auth/verify-email",
  "/api/v1/auth/password-reset/request",
  "/api/v1/auth/password-reset/confirm",
  "/api/v1/auth/invitations/accept",
]);

export interface ApiErrorShape {
  code?: string;
  message?: string;
}

export interface ApiResult<T> {
  ok: boolean;
  status: number;
  data: T | null;
  error: string | null;
  errorCode: string | null;
}

export interface ApiRequestOptions extends RequestInit {
  /** Optional Idempotency-Key header for safe mutation retries. */
  idempotencyKey?: string;
  /** Disable automatic 401 -> /api/v1/auth/refresh -> retry-once behavior. */
  skipAuthRefresh?: boolean;
}

type UnauthenticatedListener = () => void;
const unauthenticatedListeners = new Set<UnauthenticatedListener>();

export function onUnauthenticated(listener: UnauthenticatedListener): () => void {
  unauthenticatedListeners.add(listener);
  return () => {
    unauthenticatedListeners.delete(listener);
  };
}

function notifyUnauthenticated(): void {
  for (const listener of unauthenticatedListeners) {
    try {
      listener();
    } catch {
      // Never let a listener break request error propagation.
    }
  }
}

export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${name}=`;
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

type QueryScalar = string | number | boolean;

export function buildQueryString(
  params: Record<string, QueryScalar | QueryScalar[] | null | undefined>
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null && item !== "") {
          search.append(key, String(item));
        }
      }
    } else {
      search.set(key, String(value));
    }
  }
  const serialized = search.toString();
  return serialized ? `?${serialized}` : "";
}

function extractError(
  status: number,
  body: unknown
): { message: string; code: string } {
  const detail =
    typeof body === "object" && body !== null && "detail" in body
      ? (body as { detail?: unknown }).detail
      : undefined;

  if (typeof detail === "string") {
    return {
      message: detail,
      code: status === 401 ? "UNAUTHENTICATED" : status === 403 ? "FORBIDDEN" : "API_ERROR",
    };
  }
  if (typeof detail === "object" && detail !== null) {
    const shaped = detail as ApiErrorShape;
    return {
      message: shaped.message || `Request failed (${status})`,
      code:
        shaped.code ||
        (status === 401 ? "UNAUTHENTICATED" : status === 403 ? "FORBIDDEN" : "API_ERROR"),
    };
  }
  if (status === 401) {
    return { message: "Your session has expired. Please sign in again.", code: "UNAUTHENTICATED" };
  }
  if (status === 403) {
    return {
      message: "You do not have permission to perform this action.",
      code: "FORBIDDEN",
    };
  }
  return { message: `Request failed (${status})`, code: "API_ERROR" };
}

function buildHeaders(options: ApiRequestOptions, method: string): Headers {
  const headers = new Headers(options.headers || {});
  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (options.idempotencyKey && !headers.has("Idempotency-Key")) {
    headers.set("Idempotency-Key", options.idempotencyKey);
  }
  // Attach double-submit CSRF header for cookie-authenticated state-changing requests.
  // Auth tokens themselves remain strictly in HttpOnly cookies (never localStorage/sessionStorage).
  if (STATE_CHANGING_METHODS.has(method)) {
    const csrfToken = readCookie(CSRF_COOKIE_NAME);
    if (csrfToken) {
      headers.set("X-CSRF-Token", csrfToken);
    }
  }
  return headers;
}

async function executeFetch<T>(
  path: string,
  options: ApiRequestOptions
): Promise<ApiResult<T>> {
  const method = (options.method || "GET").toUpperCase();
  const headers = buildHeaders(options, method);

  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...options,
      method,
      headers,
      credentials: "include",
    });

    const contentType = response.headers.get("content-type") || "";
    const body = contentType.includes("application/json")
      ? await response.json()
      : null;

    if (!response.ok) {
      const { message, code } = extractError(response.status, body);
      return { ok: false, status: response.status, data: null, error: message, errorCode: code };
    }

    return { ok: true, status: response.status, data: body as T, error: null, errorCode: null };
  } catch {
    return {
      ok: false,
      status: 0,
      data: null,
      error: "Unable to reach the WiFiFlow API. Please check your connection.",
      errorCode: "NETWORK_ERROR",
    };
  }
}

/**
 * Single-flight refresh promise so concurrent 401 responses never trigger parallel
 * refresh-token rotations (which would trigger backend replay-detection revocation).
 */
let inFlightRefresh: Promise<boolean> | null = null;

export async function refreshAuthSession(): Promise<boolean> {
  if (inFlightRefresh) {
    return inFlightRefresh;
  }

  inFlightRefresh = (async () => {
    const res = await executeFetch<AuthState>("/api/v1/auth/refresh", {
      method: "POST",
      skipAuthRefresh: true,
    });
    return res.ok;
  })().finally(() => {
    inFlightRefresh = null;
  });

  return inFlightRefresh;
}

/** Reset internal single-flight refresh state (for unit tests only). */
export function _resetRefreshStateForTests(): void {
  inFlightRefresh = null;
}

function normalizedPath(path: string): string {
  const qIndex = path.indexOf("?");
  return qIndex === -1 ? path : path.slice(0, qIndex);
}

/**
 * Hardened WiFiFlow API request helper:
 * - Sends HttpOnly session cookies (`credentials: "include"`).
 * - Attaches double-submit `X-CSRF-Token` header on state-changing requests.
 * - On 401 (for non-auth paths), performs a single-flight `POST /api/v1/auth/refresh`
 *   and retries the original request at most ONCE.
 */
export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<ApiResult<T>> {
  const firstAttempt = await executeFetch<T>(path, options);

  const canAttemptRefresh =
    !firstAttempt.ok &&
    firstAttempt.status === 401 &&
    !options.skipAuthRefresh &&
    !REFRESH_EXCLUDED_PATHS.has(normalizedPath(path));

  if (!canAttemptRefresh) {
    return firstAttempt;
  }

  const refreshed = await refreshAuthSession();
  if (!refreshed) {
    notifyUnauthenticated();
    return firstAttempt;
  }

  // Retry original request at most once with freshly rotated cookies.
  const retryAttempt = await executeFetch<T>(path, {
    ...options,
    skipAuthRefresh: true,
  });

  if (!retryAttempt.ok && retryAttempt.status === 401) {
    notifyUnauthenticated();
  }
  return retryAttempt;
}
