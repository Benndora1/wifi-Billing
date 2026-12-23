import { describe, expect, it, vi } from "vitest";

import {
  claimPortalCredentials,
  fetchPortalPaymentStatus,
  initiatePortalPesapalCheckout,
  initiatePortalStkPush,
  isSafeHotspotLoginUrl,
  isSafeImageUrl,
  isSafePesapalRedirectUrl,
  isSafeRedirectUrl,
  normalizeBillingEmail,
  normalizePhoneToE164,
  PortalApiError,
  sanitizeHexColor,
  sanitizeMacAddress,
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

  it("restricts hotspot login URLs to local/private router hosts or explicit allowlist (H1)", () => {
    // Private / RFC 1918 / RFC 6598 / link-local router IPs
    expect(isSafeHotspotLoginUrl("http://192.168.88.1/login")).toBe(true);
    expect(isSafeHotspotLoginUrl("http://10.5.50.1/login")).toBe(true);
    expect(isSafeHotspotLoginUrl("http://172.16.0.1/login")).toBe(true);
    expect(isSafeHotspotLoginUrl("http://100.64.0.1/login")).toBe(true);
    expect(isSafeHotspotLoginUrl("http://169.254.1.1/login")).toBe(true);

    // Explicit allowlist
    expect(
      isSafeHotspotLoginUrl("https://hotspot.acme.example/login", ["hotspot.acme.example"]),
    ).toBe(true);

    // Arbitrary external hosts MUST be rejected to prevent credential exfiltration
    expect(isSafeHotspotLoginUrl("https://attacker.evil/steal")).toBe(false);
    expect(isSafeHotspotLoginUrl("http://8.8.8.8/login")).toBe(false);
    expect(isSafeHotspotLoginUrl("http://172.32.0.1/login")).toBe(false);

    // Embedded credentials and non-http(s) schemes MUST be rejected
    expect(isSafeHotspotLoginUrl("http://user:pass@192.168.88.1/login")).toBe(false);
    expect(isSafeHotspotLoginUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeHotspotLoginUrl("data:text/html,hi")).toBe(false);
    expect(isSafeHotspotLoginUrl(null)).toBe(false);
  });

  it("validates redirect (dst), image URLs, hex colors, and MAC addresses (M1, L1)", () => {
    expect(isSafeRedirectUrl("https://example.com/welcome")).toBe(true);
    expect(isSafeRedirectUrl("http://captive.apple.com")).toBe(true);
    expect(isSafeRedirectUrl("javascript:alert(1)")).toBe(false);
    expect(isSafeRedirectUrl("data:text/html,xss")).toBe(false);
    expect(isSafeRedirectUrl("https://user:pass@example.com")).toBe(false);
    expect(isSafeRedirectUrl(null)).toBe(false);

    expect(isSafeImageUrl("https://cdn.example.com/logo.png")).toBe(true);
    expect(isSafeImageUrl("javascript:alert(1)")).toBe(false);

    expect(sanitizeHexColor("#0284C7")).toBe("#0284C7");
    expect(sanitizeHexColor("red; background-image: url(x)")).toBe("#0284C7");
    expect(sanitizeHexColor(null)).toBe("#0284C7");

    expect(sanitizeMacAddress("aa:bb:cc:dd:ee:ff")).toBe("AA:BB:CC:DD:EE:FF");
    expect(sanitizeMacAddress("AA-BB-CC-DD-EE-FF")).toBe("AA-BB-CC-DD-EE-FF");
    expect(sanitizeMacAddress("not-a-mac")).toBeNull();
    expect(sanitizeMacAddress(null)).toBeNull();
  });

  it("sends required headers, AbortSignal, and strict payload fields for STK, status, and claim endpoints", async () => {
    const fetchMock = vi.fn<typeof fetch>();
    globalThis.fetch = fetchMock;
    const ac = new AbortController();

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
      ac.signal,
    );

    const [stkUrl, stkInit] = fetchMock.mock.calls[0];
    expect(stkUrl).toContain("/api/v1/portal/acme-wifi/payments/stk-push");
    expect((stkInit?.headers as Record<string, string>)["Idempotency-Key"]).toBe("stk-idem-1");
    expect(stkInit?.signal).toBe(ac.signal);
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
      fetchPortalPaymentStatus("acme-wifi", "intent-1", "st_abc", ac.signal),
    ).rejects.toMatchObject({
      status: 401,
      code: "PORTAL_STATUS_TOKEN_INVALID",
    } satisfies Partial<PortalApiError>);

    const [statusUrl, statusInit] = fetchMock.mock.calls[1];
    expect(statusUrl).toContain("/api/v1/portal/acme-wifi/payments/intents/intent-1/status");
    expect((statusInit?.headers as Record<string, string>)["X-Portal-Status-Token"]).toBe(
      "st_abc",
    );
    expect(statusInit?.signal).toBe(ac.signal);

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

    await claimPortalCredentials("acme-wifi", "intent-1", "ct_xyz", "claim-idem-1", ac.signal);
    const [claimUrl, claimInit] = fetchMock.mock.calls[2];
    expect(claimUrl).toContain(
      "/api/v1/portal/acme-wifi/payments/intents/intent-1/claim-credentials",
    );
    expect((claimInit?.headers as Record<string, string>)["X-Portal-Claim-Token"]).toBe("ct_xyz");
    expect((claimInit?.headers as Record<string, string>)["X-Claim-Idempotency-Key"]).toBe(
      "claim-idem-1",
    );
    expect(claimInit?.signal).toBe(ac.signal);
  });

  it("validates Pesapal redirect URLs, billing email, and sends strict Pesapal checkout payload (M13.4)", async () => {
    expect(isSafePesapalRedirectUrl("https://cybqa.pesapal.com/pesapalv3/ui/redirect?id=1")).toBe(
      true,
    );
    expect(isSafePesapalRedirectUrl("https://pay.pesapal.com/pesapalv3/ui/redirect?id=2")).toBe(
      true,
    );
    expect(isSafePesapalRedirectUrl("https://pay.pesapal.com:443/pesapalv3/ui/redirect?id=2")).toBe(
      true,
    );
    expect(isSafePesapalRedirectUrl("https://cybqa.pesapal.com:8443/pesapalv3/ui/redirect")).toBe(
      false,
    );
    expect(isSafePesapalRedirectUrl("http://cybqa.pesapal.com/pesapalv3/ui/redirect")).toBe(false);
    expect(isSafePesapalRedirectUrl("https://evil.pesapal.com.attacker.test/phish")).toBe(false);
    expect(isSafePesapalRedirectUrl("https://user:pass@pay.pesapal.com/redirect")).toBe(false);
    expect(isSafePesapalRedirectUrl("javascript:alert(1)")).toBe(false);
    expect(isSafePesapalRedirectUrl(null)).toBe(false);

    expect(normalizeBillingEmail("  User@Example.COM ")).toBe("user@example.com");
    expect(normalizeBillingEmail("not-an-email")).toBeNull();
    expect(normalizeBillingEmail("")).toBeNull();

    const fetchMock = vi.fn<typeof fetch>();
    globalThis.fetch = fetchMock;
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          payment_intent_id: "pp-intent-1",
          internal_reference: "WFPP-1234",
          status: "PENDING_CONFIRMATION",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          redirect_url: "https://cybqa.pesapal.com/pesapalv3/ui/redirect?id=trk-1",
          accepted: true,
          ambiguous: false,
          expires_at: "2026-12-02T12:00:00Z",
          message: "Redirecting...",
          status_token: "st_pp_1",
          claim_token: "ct_pp_1",
        }),
        { status: 201 },
      ),
    );

    const res = await initiatePortalPesapalCheckout(
      "acme-wifi",
      {
        internet_package_id: "pkg-1h",
        payer_email: "guest@example.com",
        link_login_only: "http://192.168.88.1/login",
        dst_url: "https://example.com",
      },
      "pesapal-idem-1",
    );
    expect(res.payment_intent_id).toBe("pp-intent-1");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain("/api/v1/portal/acme-wifi/payments/pesapal/checkout");
    expect((init?.headers as Record<string, string>)["Idempotency-Key"]).toBe("pesapal-idem-1");
    const sentBody = JSON.parse(String(init?.body)) as Record<string, unknown>;
    expect(sentBody).not.toHaveProperty("callback_url");
    expect(sentBody).not.toHaveProperty("cancellation_url");
    expect(sentBody.link_login_only).toBe("http://192.168.88.1/login");
  });
});
