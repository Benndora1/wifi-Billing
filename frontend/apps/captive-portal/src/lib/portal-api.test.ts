import { describe, expect, it, vi } from "vitest";

import {
  claimPortalCredentials,
  fetchPortalPaymentStatus,
  initiatePortalStkPush,
  isSafeHotspotLoginUrl,
  isSafeImageUrl,
  normalizePhoneToE164,
  PortalApiError,
} from "@/lib/portal-api";

describe("portal-api helpers", () => {
  it("normalizes Kenyan and international E.164 phone numbers", () => {
    expect(normalizePhoneToE164("0712345678")).toBe("+254712345678");
    expect(normalizePhoneToE164("0112 345-678")).toBe("+254112345678");
    expect(normalizePhoneToE164("254712345678")).toBe("+254712345678");
    expect(normalizePhoneToE164("+254712345678")).toBe("+254712345678");
    expect(normalizePhoneToE164("+14155552671")).toBe("+14155552671");
    expect(normalizePhoneToE164("123")).toBeNull();
    expect(normalizePhoneToE164("not-a-phone")).toBeNull();
    expect(normalizePhoneToE164("")).toBeNull();
  });

  it("allows only http/https URLs for hotspot login and logo images", () => {
    expect(isSafeHotspotLoginUrl("http://192.168.88.1/login")).toBe(true);
    expect(isSafeHotspotLoginUrl("https://hotspot.example.com/login")).toBe(true);
    expect(isSafeHotspotLoginUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeHotspotLoginUrl("data:text/html,hi")).toBe(false);
    expect(isSafeHotspotLoginUrl(null)).toBe(false);

    expect(isSafeImageUrl("https://cdn.example.com/logo.png")).toBe(true);
    expect(isSafeImageUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeImageUrl(null)).toBe(false);
  });

  it("sends required headers and strict payload fields for STK, status, and claim endpoints", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    globalThis.fetch = fetchMock;

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          payment_intent_id: "intent-1",
          internal_reference: "WF1234567890",
          status: "PENDING_CONFIRMATION",
          package_name: "1 Hour",
          expected_amount: "50.00",
          currency_code: "KES",
          expires_at: "2026-11-28T18:00:00Z",
          message: "Prompt sent",
          status_token: "st_abc",
          claim_token: "ct_xyz",
        }),
        { status: 201 },
      ),
    );

    await initiatePortalStkPush(
      "acme-wifi",
      {
        internet_package_id: "pkg-1",
        payer_phone_e164: "+254712345678",
        mac_address: "AA:BB:CC:DD:EE:FF",
      },
      "stk-idem-1",
    );

    const [stkUrl, stkInit] = fetchMock.mock.calls[0];
    expect(stkUrl).toContain("/api/v1/portal/acme-wifi/payments/stk-push");
    expect((stkInit?.headers as Record<string, string>)["Idempotency-Key"]).toBe("stk-idem-1");
    expect(JSON.parse(String(stkInit?.body))).toEqual({
      internet_package_id: "pkg-1",
      payer_phone_e164: "+254712345678",
      mac_address: "AA:BB:CC:DD:EE:FF",
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: { code: "PORTAL_STATUS_TOKEN_INVALID", message: "Expired" },
        }),
        { status: 401 },
      ),
    );

    await expect(
      fetchPortalPaymentStatus("acme-wifi", "intent-1", "st_abc"),
    ).rejects.toMatchObject({
      status: 401,
      code: "PORTAL_STATUS_TOKEN_INVALID",
    } satisfies Partial<PortalApiError>);

    const [statusUrl, statusInit] = fetchMock.mock.calls[1];
    expect(statusUrl).toContain("/api/v1/portal/acme-wifi/payments/intents/intent-1/status");
    expect((statusInit?.headers as Record<string, string>)["X-Portal-Status-Token"]).toBe(
      "st_abc",
    );

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          hotspot_username: "hs_user_1",
          hotspot_password: "secret_pw_1",
          package_name: "1 Hour",
          rate_limit: "5M/10M",
          session_timeout_seconds: 3600,
          expires_at: "2026-11-28T19:00:00Z",
          message: "Ready",
        }),
        { status: 200 },
      ),
    );

    await claimPortalCredentials("acme-wifi", "intent-1", "ct_xyz", "claim-idem-1");
    const [claimUrl, claimInit] = fetchMock.mock.calls[2];
    expect(claimUrl).toContain(
      "/api/v1/portal/acme-wifi/payments/intents/intent-1/claim-credentials",
    );
    expect((claimInit?.headers as Record<string, string>)["X-Portal-Claim-Token"]).toBe("ct_xyz");
    expect((claimInit?.headers as Record<string, string>)["X-Claim-Idempotency-Key"]).toBe(
      "claim-idem-1",
    );
  });
});
