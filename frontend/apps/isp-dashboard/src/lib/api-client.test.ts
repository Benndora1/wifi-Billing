import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  _resetRefreshStateForTests,
  apiRequest,
  buildQueryString,
  onUnauthenticated,
} from "./api-client";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("api-client", () => {
  beforeEach(() => {
    _resetRefreshStateForTests();
    document.cookie = "wiflow_csrf_token=csrf-test-token; path=/";
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("attaches X-CSRF-Token on state-changing requests and uses include credentials", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(jsonResponse(200, { ok: true }));

    const res = await apiRequest<{ ok: boolean }>("/api/v1/tenants/me/settings", {
      method: "PATCH",
      body: JSON.stringify({ brand_name: "Savannah Fiber" }),
      idempotencyKey: "idem-123",
    });

    expect(res.ok).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0];
    expect(init?.credentials).toBe("include");
    const headers = init?.headers as Headers;
    expect(headers.get("X-CSRF-Token")).toBe("csrf-test-token");
    expect(headers.get("Idempotency-Key")).toBe("idem-123");
    expect(window.localStorage.length).toBe(0);
  });

  it("deduplicates concurrent 401 responses into a single /api/v1/auth/refresh call and retries once", async () => {
    let callCount = 0;
    let refreshCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCount += 1;
        await new Promise((r) => setTimeout(r, 10));
        return jsonResponse(200, { session_id: "s-new" });
      }
      callCount += 1;
      // First two calls (one per concurrent request) return 401; retried calls return 200.
      if (callCount <= 2) {
        return jsonResponse(401, {
          detail: { code: "INVALID_TOKEN", message: "Expired" },
        });
      }
      return jsonResponse(200, { items: [url] });
    });

    const [r1, r2] = await Promise.all([
      apiRequest<{ items: string[] }>("/api/v1/routers"),
      apiRequest<{ items: string[] }>("/api/v1/customers"),
    ]);

    expect(refreshCount).toBe(1);
    expect(r1.ok).toBe(true);
    expect(r2.ok).toBe(true);
  });

  it("never retries more than once if retry also returns 401 and notifies listeners", async () => {
    let resourceCalls = 0;
    let refreshCalls = 0;
    const unauthSpy = vi.fn();
    const unsub = onUnauthenticated(unauthSpy);

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/refresh")) {
        refreshCalls += 1;
        return jsonResponse(200, { session_id: "s-2" });
      }
      resourceCalls += 1;
      return jsonResponse(401, { detail: { code: "UNAUTHENTICATED", message: "Denied" } });
    });

    const res = await apiRequest("/api/v1/routers");
    unsub();

    expect(res.ok).toBe(false);
    expect(res.status).toBe(401);
    expect(refreshCalls).toBe(1);
    expect(resourceCalls).toBe(2);
    expect(unauthSpy).toHaveBeenCalledTimes(1);
  });

  it("does not attempt refresh on /api/v1/auth/login 401 and returns structured 403 error", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        jsonResponse(401, { detail: { code: "INVALID_CREDENTIALS", message: "Bad login" } })
      )
      .mockResolvedValueOnce(
        jsonResponse(403, { detail: { code: "PERMISSION_DENIED", message: "Forbidden" } })
      );

    const loginRes = await apiRequest("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: "a@b.com", password: "wrong" }),
    });
    expect(loginRes.ok).toBe(false);
    expect(loginRes.errorCode).toBe("INVALID_CREDENTIALS");

    const forbiddenRes = await apiRequest("/api/v1/platform/tenants");
    expect(forbiddenRes.ok).toBe(false);
    expect(forbiddenRes.status).toBe(403);
    expect(forbiddenRes.errorCode).toBe("PERMISSION_DENIED");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("serializes query strings including arrays while omitting empty values", () => {
    expect(
      buildQueryString({
        status: ["ACTIVE", "DEGRADED"],
        limit: 20,
        offset: 0,
        search: "",
        unused: undefined,
      })
    ).toBe("?status=ACTIVE&status=DEGRADED&limit=20&offset=0");
  });
});
