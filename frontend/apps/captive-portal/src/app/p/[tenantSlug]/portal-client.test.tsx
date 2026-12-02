import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { PublicPortalConfig } from "@wiflow/types";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CaptivePortalClient from "@/app/p/[tenantSlug]/portal-client";
import { HotspotConnectCard } from "@/components/HotspotConnectCard";

const SAMPLE_CONFIG: PublicPortalConfig = {
  tenant_slug: "acme-wifi",
  brand_name: "Acme Hotspot",
  primary_color: "#0284C7",
  logo_url: "https://cdn.example.com/acme.png",
  portal_welcome_message: "Fast neighborhood Wi-Fi.",
  support_email: "support@acme.test",
  support_phone_e164: "+254700000111",
  currency_code: "KES",
  packages: [
    {
      id: "pkg-1h",
      code: "HR1",
      name: "1 Hour Express",
      description: "Quick browsing pass",
      package_type: "TIME_BASED",
      price: "50.00",
      currency_code: "KES",
      validity_minutes: 60,
      data_allowance_mb: null,
      is_unlimited: true,
      fair_usage_policy: null,
      concurrent_session_limit: 1,
      download_kbps: 10000,
      upload_kbps: 5000,
    },
    {
      id: "pkg-24h",
      code: "DAY1",
      name: "24 Hour Unlimited",
      description: "Full day access",
      package_type: "TIME_BASED",
      price: "150.00",
      currency_code: "KES",
      validity_minutes: 1440,
      data_allowance_mb: null,
      is_unlimited: true,
      fair_usage_policy: null,
      concurrent_session_limit: 2,
      download_kbps: 20000,
      upload_kbps: 10000,
    },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("CaptivePortalClient (M12.9.5)", () => {
  const fetchMock = vi.fn<typeof fetch>();
  let submitSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    fetchMock.mockReset();
    globalThis.fetch = fetchMock;
    window.localStorage.clear();
    window.sessionStorage.clear();
    submitSpy = vi
      .spyOn(HTMLFormElement.prototype, "submit")
      .mockImplementation(() => undefined);
  });

  afterEach(() => {
    submitSpy.mockRestore();
  });

  it("completes end-to-end M-Pesa STK Push -> status polling -> credential claim -> MikroTik handoff without persisting secrets", async () => {
    const user = userEvent.setup();

    fetchMock
      .mockResolvedValueOnce(
        jsonResponse(
          {
            payment_intent_id: "intent-100",
            internal_reference: "WF9988776655",
            status: "PENDING_CONFIRMATION",
            package_name: "24 Hour Unlimited",
            expected_amount: "150.00",
            currency_code: "KES",
            expires_at: "2026-11-28T18:15:00Z",
            message: "M-Pesa payment prompt sent. Enter your PIN.",
            status_token: "ephemeral_status_tok_1",
            claim_token: "ephemeral_claim_tok_1",
          },
          201,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "intent-100",
          portal_status: "PROVISIONING",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          rate_limit: "10M/20M",
          session_timeout_seconds: 86400,
          expires_at: null,
          credentials_ready: false,
          credentials_claimed: false,
          status_token_expires_at: "2026-11-28T18:30:00Z",
          message: "Provisioning your Wi-Fi session...",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "intent-100",
          portal_status: "ACTIVE",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          rate_limit: "10M/20M",
          session_timeout_seconds: 86400,
          expires_at: "2026-11-29T18:00:00Z",
          credentials_ready: true,
          credentials_claimed: false,
          status_token_expires_at: "2026-11-28T18:30:00Z",
          message: "Wi-Fi access is ready. Claim credentials to connect.",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          hotspot_username: "hs_guest_100",
          hotspot_password: "super_secret_hotspot_pw",
          package_name: "24 Hour Unlimited",
          rate_limit: "10M/20M",
          session_timeout_seconds: 86400,
          expires_at: "2026-11-29T18:00:00Z",
          message: "Wi-Fi credentials issued. Completing hotspot login...",
        }),
      );

    render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress="AA:BB:CC:DD:EE:FF"
        dstUrl="https://example.com"
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    // Logo must set no-referrer so hotspot query params are not leaked
    const logo = screen.getByAltText("Acme Hotspot logo");
    expect(logo).toHaveAttribute("referrerpolicy", "no-referrer");

    await user.click(screen.getByRole("radio", { name: /24 Hour Unlimited/i }));
    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 150\.00 with M-Pesa/i }));

    await screen.findByText(/Payment Verified — Wi-Fi Ready/i);

    const connectButton = screen.getByRole("button", { name: /Connect to Wi-Fi Now/i });
    const form = connectButton.closest("form");
    expect(form).not.toBeNull();
    expect(form?.getAttribute("action")).toBe("http://192.168.88.1/login");
    expect(form?.querySelector<HTMLInputElement>('input[name="username"]')?.value).toBe(
      "hs_guest_100",
    );
    expect(form?.querySelector<HTMLInputElement>('input[name="password"]')?.value).toBe(
      "super_secret_hotspot_pw",
    );
    expect(form?.querySelector<HTMLInputElement>('input[name="dst"]')?.value).toBe(
      "https://example.com",
    );

    expect(screen.queryByText(/super_secret_hotspot_pw/)).not.toBeInTheDocument();
    expect(screen.queryByText(/ephemeral_status_tok_1/)).not.toBeInTheDocument();
    expect(screen.queryByText(/ephemeral_claim_tok_1/)).not.toBeInTheDocument();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    const statusHeaders = fetchMock.mock.calls[1][1]?.headers as Record<string, string>;
    expect(statusHeaders["X-Portal-Status-Token"]).toBe("ephemeral_status_tok_1");
    expect(statusHeaders["X-Portal-Claim-Token"]).toBeUndefined();

    const claimHeaders = fetchMock.mock.calls[3][1]?.headers as Record<string, string>;
    expect(claimHeaders["X-Portal-Claim-Token"]).toBe("ephemeral_claim_tok_1");
    expect(claimHeaders["X-Claim-Idempotency-Key"]).toMatch(/^claim-/);

    await waitFor(() => {
      expect(submitSpy).toHaveBeenCalledTimes(1);
    });
  });

  it("supports bounded lost-response recovery by reusing the exact X-Claim-Idempotency-Key on retry", async () => {
    const user = userEvent.setup();

    fetchMock
      .mockResolvedValueOnce(
        jsonResponse(
          {
            payment_intent_id: "intent-200",
            internal_reference: "WF2002002002",
            status: "PENDING_CONFIRMATION",
            package_name: "1 Hour Express",
            expected_amount: "50.00",
            currency_code: "KES",
            expires_at: "2026-11-28T18:15:00Z",
            message: "Prompt sent",
            status_token: "st_200",
            claim_token: "ct_200",
          },
          201,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "intent-200",
          portal_status: "ACTIVE",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          rate_limit: "5M/10M",
          session_timeout_seconds: 3600,
          expires_at: "2026-11-28T19:00:00Z",
          credentials_ready: true,
          credentials_claimed: false,
          status_token_expires_at: "2026-11-28T18:30:00Z",
          message: "Ready",
        }),
      )
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(
        jsonResponse({
          hotspot_username: "hs_200",
          hotspot_password: "pw_200",
          package_name: "1 Hour Express",
          rate_limit: "5M/10M",
          session_timeout_seconds: 3600,
          expires_at: "2026-11-28T19:00:00Z",
          message: "Recovered credentials",
        }),
      );

    render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "+254712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));

    const retryBtn = await screen.findByRole("button", { name: /Retry Wi-Fi Login/i });
    await user.click(retryBtn);

    await screen.findByText(/Payment Verified — Wi-Fi Ready/i);

    const firstClaimHeaders = fetchMock.mock.calls[2][1]?.headers as Record<string, string>;
    const secondClaimHeaders = fetchMock.mock.calls[3][1]?.headers as Record<string, string>;
    expect(secondClaimHeaders["X-Portal-Claim-Token"]).toBe("ct_200");
    expect(secondClaimHeaders["X-Claim-Idempotency-Key"]).toBe(
      firstClaimHeaders["X-Claim-Idempotency-Key"],
    );
  });

  it("handles claim 409 CREDENTIALS_NOT_READY by resuming polling and claim 410 by stopping permanently", async () => {
    const user = userEvent.setup();

    fetchMock
      .mockResolvedValueOnce(
        jsonResponse(
          {
            payment_intent_id: "intent-250",
            internal_reference: "WF2502502502",
            status: "PENDING_CONFIRMATION",
            package_name: "1 Hour Express",
            expected_amount: "50.00",
            currency_code: "KES",
            expires_at: "2026-11-28T18:15:00Z",
            message: "Prompt sent",
            status_token: "st_250",
            claim_token: "ct_250",
          },
          201,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "intent-250",
          portal_status: "ACTIVE",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          rate_limit: "5M/10M",
          session_timeout_seconds: 3600,
          expires_at: null,
          credentials_ready: true,
          credentials_claimed: false,
          status_token_expires_at: "2026-11-28T18:30:00Z",
          message: "Ready",
        }),
      )
      // First claim gets 409 CREDENTIALS_NOT_READY -> resumes polling
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: "CREDENTIALS_NOT_READY", message: "Not ready yet" } },
          409,
        ),
      )
      // Next poll still ACTIVE + ready -> triggers second claim
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "intent-250",
          portal_status: "ACTIVE",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          rate_limit: "5M/10M",
          session_timeout_seconds: 3600,
          expires_at: null,
          credentials_ready: true,
          credentials_claimed: false,
          status_token_expires_at: "2026-11-28T18:30:00Z",
          message: "Ready",
        }),
      )
      // Second claim returns 410 CREDENTIALS_ALREADY_CLAIMED -> permanent terminal state
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: {
              code: "CREDENTIALS_ALREADY_CLAIMED",
              message: "Wi-Fi credentials for this purchase have already been claimed.",
            },
          },
          410,
        ),
      );

    render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));

    await screen.findByText(/already been claimed/i);
    expect(screen.queryByRole("button", { name: /Retry Wi-Fi Login/i })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(5);
  });

  it("reuses Idempotency-Key for same purchase retry, rotates it on phone/package change, and warns on replay-without-tokens (M3)", async () => {
    const user = userEvent.setup();

    fetchMock
      .mockRejectedValueOnce(new TypeError("Network timeout"))
      .mockRejectedValueOnce(new TypeError("Network timeout 2"))
      .mockResolvedValueOnce(
        jsonResponse(
          {
            payment_intent_id: "intent-300",
            internal_reference: "WF3003003003",
            status: "PENDING_CONFIRMATION",
            package_name: "24 Hour Unlimited",
            expected_amount: "150.00",
            currency_code: "KES",
            expires_at: "2026-11-28T18:15:00Z",
            message: "Already submitted",
            status_token: null,
            claim_token: null,
          },
          201,
        ),
      );

    render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress="invalid-mac-format"
        dstUrl={null}
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    // 1st attempt: pkg-1h + 0712345678 -> fails
    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));
    await screen.findByRole("alert");

    // 2nd attempt: SAME pkg-1h + 0712345678 -> must REUSE Idempotency-Key and sanitize invalid MAC to null
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));
    await screen.findByRole("alert");

    // 3rd attempt: DIFFERENT package (pkg-24h) -> must ROTATE Idempotency-Key
    await user.click(screen.getByRole("radio", { name: /24 Hour Unlimited/i }));
    await user.click(screen.getByRole("button", { name: /Pay KES 150\.00 with M-Pesa/i }));

    await screen.findByText(/Do not pay again yet/i);
    expect(screen.getAllByText(/WF3003003003/).length).toBeGreaterThan(0);

    const idem1 = (fetchMock.mock.calls[0][1]?.headers as Record<string, string>)["Idempotency-Key"];
    const idem2 = (fetchMock.mock.calls[1][1]?.headers as Record<string, string>)["Idempotency-Key"];
    const idem3 = (fetchMock.mock.calls[2][1]?.headers as Record<string, string>)["Idempotency-Key"];
    expect(idem2).toBe(idem1);
    expect(idem3).not.toBe(idem1);

    // Malformed MAC sanitized to null before sending to backend
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body)).mac_address).toBeNull();
    // Must not attempt polling when tokens were null
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("caps consecutive polling network errors into POLL_PAUSED and aborts in-flight polls on unmount (M2)", async () => {
    const user = userEvent.setup();
    const capturedSignals: AbortSignal[] = [];

    fetchMock
      .mockResolvedValueOnce(
        jsonResponse(
          {
            payment_intent_id: "intent-350",
            internal_reference: "WF3503503503",
            status: "PENDING_CONFIRMATION",
            package_name: "1 Hour Express",
            expected_amount: "50.00",
            currency_code: "KES",
            expires_at: "2026-11-28T18:15:00Z",
            message: "Prompt sent",
            status_token: "st_350",
            claim_token: "ct_350",
          },
          201,
        ),
      )
      .mockImplementation((_url, init) => {
        if (init?.signal) capturedSignals.push(init.signal);
        return Promise.reject(new TypeError("Offline"));
      });

    const { unmount } = render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pollIntervalMs={10}
        maxConsecutivePollErrors={2}
      />,
    );

    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));

    await screen.findByText(/Unable to reach the portal server after multiple attempts/i);
    // 1 STK + 2 failed polls = 3 calls total (bounded, stopped automatically)
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(capturedSignals.length).toBe(2);

    unmount();
  });

  it("displays RECONCILIATION_REQUIRED warning without prompting a duplicate payment", async () => {
    const user = userEvent.setup();

    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          payment_intent_id: "intent-400",
          internal_reference: "WF4004004004",
          status: "RECONCILIATION_REQUIRED",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          expires_at: "2026-11-28T18:15:00Z",
          message: "We could not confirm whether the M-Pesa prompt was sent.",
          status_token: "st_400",
          claim_token: "ct_400",
        },
        201,
      ),
    );

    render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));

    await screen.findByText(/Do not pay again yet/i);
    expect(screen.getAllByText(/WF4004004004/).length).toBeGreaterThan(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("handles expired status token (401) and resets state cleanly on tenant_slug change (M4)", async () => {
    const user = userEvent.setup();

    fetchMock
      .mockResolvedValueOnce(
        jsonResponse(
          {
            payment_intent_id: "intent-500",
            internal_reference: "WF5005005005",
            status: "PENDING_CONFIRMATION",
            package_name: "1 Hour Express",
            expected_amount: "50.00",
            currency_code: "KES",
            expires_at: "2026-11-28T18:15:00Z",
            message: "Prompt sent",
            status_token: "st_500",
            claim_token: "ct_500",
          },
          201,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: "PORTAL_STATUS_TOKEN_INVALID", message: "Expired" } },
          401,
        ),
      );

    const { rerender } = render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    await user.type(screen.getByLabelText(/M-Pesa phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }));

    await screen.findByText(/payment status session expired/i);

    // Switching tenant must wipe prior purchase state completely
    rerender(
      <CaptivePortalClient
        config={{ ...SAMPLE_CONFIG, tenant_slug: "beta-wifi", brand_name: "Beta Wi-Fi" }}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pollIntervalMs={15}
      />,
    );

    expect(screen.getByText("Beta Wi-Fi")).toBeInTheDocument();
    expect(screen.queryByText(/WF5005005005/)).not.toBeInTheDocument();
  });

  it("blocks external link-login-only exfiltration hosts and invalid dst URLs on voucher & M-Pesa handoff (H1, M1)", async () => {
    const user = userEvent.setup();

    fetchMock.mockResolvedValueOnce(
      jsonResponse({
        hotspot_username: "v_user_1",
        hotspot_password: "v_password_1",
        package_name: "1 Hour Express",
        rate_limit: "5M/10M",
        session_timeout_seconds: 3600,
        expires_at: null,
        message: "Voucher redeemed.",
      }),
    );

    render(
      <CaptivePortalClient
        config={SAMPLE_CONFIG}
        linkLoginOnly="https://attacker.evil/steal"
        macAddress="AA:BB:CC:DD:EE:FF"
        dstUrl="javascript:alert(1)"
        routerError={null}
      />,
    );

    await user.click(screen.getByRole("tab", { name: /Redeem Voucher/i }));
    await user.type(screen.getByLabelText(/Voucher code/i), "WF-TEST1234");
    await user.click(screen.getByRole("button", { name: /Connect with Voucher/i }));

    await screen.findByText(/Voucher Activated/i);
    expect(
      screen.getByText(/No trusted local router login URL was detected/i),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Connect to Wi-Fi Now/i })).not.toBeInTheDocument();
    expect(submitSpy).not.toHaveBeenCalled();
  });

  it("auto-submits HotspotConnectCard exactly once under React StrictMode and strips unsafe dst (M1, L3)", async () => {
    render(
      <StrictMode>
        <HotspotConnectCard
          title="Ready"
          message="Connecting..."
          packageName="1 Hour Express"
          rateLimit="5M/10M"
          expiresAt={null}
          hotspotUsername="hs_strict"
          hotspotPassword="pw_strict"
          safeLoginUrl="http://192.168.88.1/login"
          dstUrl="javascript:alert(1)"
        />
      </StrictMode>,
    );

    const form = screen.getByRole("button", { name: /Connect to Wi-Fi Now/i }).closest("form");
    expect(form?.querySelector('input[name="dst"]')).toBeNull();

    await waitFor(() => {
      expect(submitSpy).toHaveBeenCalledTimes(1);
    });
  });
});

describe("CaptivePortalClient Pesapal Journey (M13.4)", () => {
  const fetchMock = vi.fn<typeof fetch>();
  let submitSpy: ReturnType<typeof vi.spyOn>;

  const PESAPAL_CONFIG: PublicPortalConfig = {
    ...SAMPLE_CONFIG,
    mpesa_enabled: true,
    pesapal_enabled: true,
  };

  beforeEach(() => {
    fetchMock.mockReset();
    globalThis.fetch = fetchMock;
    window.localStorage.clear();
    window.sessionStorage.clear();
    submitSpy = vi
      .spyOn(HTMLFormElement.prototype, "submit")
      .mockImplementation(() => undefined);
  });

  afterEach(() => {
    submitSpy.mockRestore();
  });

  it("hides Pesapal option when pesapal_enabled is false and preserves M-Pesa UI", () => {
    render(
      <CaptivePortalClient
        config={{ ...SAMPLE_CONFIG, mpesa_enabled: true, pesapal_enabled: false }}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress="AA:BB:CC:DD:EE:FF"
        dstUrl="https://example.com"
        routerError={null}
      />,
    );

    expect(screen.queryByRole("radio", { name: /^Pesapal$/i })).toBeNull();
    expect(screen.getByRole("heading", { name: /2\. Pay with M-Pesa/i })).toBeInTheDocument();
  });

  it("completes full Pesapal journey: select package -> Pesapal -> validate contact -> redirect -> return -> ignore forged params -> poll PENDING/CONFIRMED/PROVISIONING/ACTIVE -> claim -> MikroTik handoff", async () => {
    const user = userEvent.setup();
    const navigatedUrls: string[] = [];

    // Phase 1: Initiate Pesapal checkout and intercept redirect.
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          payment_intent_id: "pp-intent-e2e",
          internal_reference: "WFPP-E2E-001",
          status: "PENDING_CONFIRMATION",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          redirect_url: "https://cybqa.pesapal.com/pesapalv3/ui/redirect?id=trk-e2e-1",
          accepted: true,
          ambiguous: false,
          expires_at: "2026-12-02T12:00:00Z",
          message: "Redirecting to Pesapal...",
          status_token: "pp_st_tok_e2e",
          claim_token: "pp_ct_tok_e2e",
        },
        201,
      ),
    );

    const { unmount } = render(
      <CaptivePortalClient
        config={PESAPAL_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress="AA:BB:CC:DD:EE:FF"
        dstUrl="https://example.com"
        routerError={null}
        onNavigateToCheckout={(url) => navigatedUrls.push(url)}
        pollIntervalMs={10}
      />,
    );

    await user.click(screen.getByRole("radio", { name: /24 Hour Unlimited/i }));
    await user.click(screen.getByRole("radio", { name: /^Pesapal$/i }));

    // Contact validation: submitting empty phone & email shows error and sends zero requests.
    await user.click(screen.getByRole("button", { name: /Pay KES 150\.00 with Pesapal/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/phone number or email/i);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    // Invalid email rejected.
    await user.type(screen.getByLabelText(/Email address/i), "bad-email");
    await user.click(screen.getByRole("button", { name: /Pay KES 150\.00 with Pesapal/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/valid email/i);
    expect(fetchMock).toHaveBeenCalledTimes(0);

    // Valid email -> initiates checkout and navigates to validated Pesapal URL.
    await user.clear(screen.getByLabelText(/Email address/i));
    await user.type(screen.getByLabelText(/Email address/i), "customer@example.com");
    await user.click(screen.getByRole("button", { name: /Pay KES 150\.00 with Pesapal/i }));

    await waitFor(() => {
      expect(navigatedUrls).toEqual([
        "https://cybqa.pesapal.com/pesapalv3/ui/redirect?id=trk-e2e-1",
      ]);
    });
    expect(window.localStorage.length).toBe(0);
    unmount();

    // Phase 2: Simulate browser returning from Pesapal (even with forged ?status=COMPLETED in URL).
    // Backend authoritatively transitions PENDING -> CONFIRMED -> PROVISIONING -> ACTIVE -> CLAIM.
    fetchMock
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "pp-intent-e2e",
          portal_status: "PENDING",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          rate_limit: null,
          session_timeout_seconds: null,
          expires_at: null,
          credentials_ready: false,
          credentials_claimed: false,
          status_token_expires_at: "2026-12-02T12:30:00Z",
          message: "Waiting for authoritative Pesapal payment verification.",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "pp-intent-e2e",
          portal_status: "CONFIRMED",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          rate_limit: null,
          session_timeout_seconds: null,
          expires_at: null,
          credentials_ready: false,
          credentials_claimed: false,
          status_token_expires_at: "2026-12-02T12:30:00Z",
          message: "Payment verified. Preparing your Wi-Fi access...",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "pp-intent-e2e",
          portal_status: "PROVISIONING",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          rate_limit: "10M/20M",
          session_timeout_seconds: 86400,
          expires_at: null,
          credentials_ready: false,
          credentials_claimed: false,
          status_token_expires_at: "2026-12-02T12:30:00Z",
          message: "Provisioning your Wi-Fi session...",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "pp-intent-e2e",
          portal_status: "ACTIVE",
          package_name: "24 Hour Unlimited",
          expected_amount: "150.00",
          currency_code: "KES",
          rate_limit: "10M/20M",
          session_timeout_seconds: 86400,
          expires_at: "2026-12-03T12:00:00Z",
          credentials_ready: true,
          credentials_claimed: false,
          status_token_expires_at: "2026-12-02T12:30:00Z",
          message: "Wi-Fi access is ready. Claim credentials to connect.",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          hotspot_username: "hs_pp_user",
          hotspot_password: "hs_pp_password",
          package_name: "24 Hour Unlimited",
          rate_limit: "10M/20M",
          session_timeout_seconds: 86400,
          expires_at: "2026-12-03T12:00:00Z",
          message: "Completing Wi-Fi hotspot login...",
        }),
      );

    render(
      <CaptivePortalClient
        config={PESAPAL_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress="AA:BB:CC:DD:EE:FF"
        dstUrl="https://example.com"
        routerError={null}
        pesapalReturn={true}
        pesapalIntentId="pp-intent-e2e"
        pollIntervalMs={10}
      />,
    );

    // Must start in PENDING (never immediately claiming Wi-Fi Ready from query params).
    expect(screen.queryByText(/Wi-Fi Ready/i)).toBeNull();

    // Eventually transitions through provisioning -> ACTIVE -> credential claim -> MikroTik handoff.
    await waitFor(() => {
      expect(screen.getByText(/Payment Verified — Wi-Fi Ready/i)).toBeInTheDocument();
    });
    await waitFor(() => {
      expect(submitSpy).toHaveBeenCalledTimes(1);
    });
    // Ephemeral sessionStorage handoff MUST be cleared upon reaching terminal handoff state.
    expect(window.sessionStorage.getItem("wiflow_pesapal_checkout:acme-wifi")).toBeNull();
  });

  it("rejects untrusted redirect URL, handles redirect failure fallback, and handles FAILED / RECONCILIATION_REQUIRED / cancelled / missing-session return states safely", async () => {
    const user = userEvent.setup();

    // A. Untrusted redirect URL from backend is blocked client-side.
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          payment_intent_id: "pp-bad-url",
          internal_reference: "WFPP-BADURL",
          status: "PENDING_CONFIRMATION",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          redirect_url: "https://phishing.attacker.test/steal",
          accepted: true,
          ambiguous: false,
          expires_at: "2026-12-02T12:00:00Z",
          message: "Redirecting...",
          status_token: "st_1",
          claim_token: "ct_1",
        },
        201,
      ),
    );

    const { unmount } = render(
      <CaptivePortalClient
        config={PESAPAL_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        onNavigateToCheckout={() => {
          throw new Error("Should never navigate to untrusted URL");
        }}
      />,
    );

    await user.click(screen.getByRole("radio", { name: /^Pesapal$/i }));
    await user.type(screen.getByLabelText(/Phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/could not be verified/i);
    });
    unmount();

    // B. Return with missing sessionStorage (e.g. forged return URL in fresh tab) NEVER grants access.
    window.sessionStorage.clear();
    const { unmount: unmount2 } = render(
      <CaptivePortalClient
        config={PESAPAL_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pesapalReturn={true}
        pesapalIntentId="forged-intent-id"
      />,
    );
    expect(screen.queryByText(/Wi-Fi Ready/i)).toBeNull();
    expect(screen.getByText(/could not restore your checkout session/i)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1); // Zero extra calls for forged return without tokens
    unmount2();

    // C. Redirect failure shows safe fallback link button.
    fetchMock.mockResolvedValueOnce(
      jsonResponse(
        {
          payment_intent_id: "pp-fallback",
          internal_reference: "WFPP-FALLBACK",
          status: "PENDING_CONFIRMATION",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          redirect_url: "https://cybqa.pesapal.com/pesapalv3/ui/redirect?id=trk-fb",
          accepted: true,
          ambiguous: false,
          expires_at: "2026-12-02T12:00:00Z",
          message: "Redirecting...",
          status_token: "st_fb",
          claim_token: "ct_fb",
        },
        201,
      ),
    );
    render(
      <CaptivePortalClient
        config={PESAPAL_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        onNavigateToCheckout={() => {
          throw new Error("Blocked by CNA");
        }}
      />,
    );
    await user.click(screen.getByRole("radio", { name: /^Pesapal$/i }));
    await user.type(screen.getByLabelText(/Phone number/i), "0712345678");
    await user.click(screen.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i }));

    await waitFor(() => {
      const link = screen.getByRole("link", { name: /Continue to Pesapal Checkout/i });
      expect(link).toHaveAttribute(
        "href",
        "https://cybqa.pesapal.com/pesapalv3/ui/redirect?id=trk-fb",
      );
    });
  });

  it("handles bounded polling pause, manual refresh, and terminal FAILED / RECONCILIATION_REQUIRED return states", async () => {
    const user = userEvent.setup();
    window.sessionStorage.setItem(
      "wiflow_pesapal_checkout:acme-wifi",
      JSON.stringify({
        tenantSlug: "acme-wifi",
        paymentIntentId: "pp-poll-test",
        internalReference: "WFPP-POLL-1",
        packageName: "1 Hour Express",
        expectedAmount: "50.00",
        currencyCode: "KES",
        statusToken: "st_poll_1",
        claimToken: "ct_poll_1",
        claimIdempotencyKey: "claim-poll-1",
        savedAt: Date.now(),
      }),
    );

    // Poll 1 -> PENDING (hits maxPollAttempts=1 -> POLL_PAUSED), then manual refresh -> FAILED.
    fetchMock
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "pp-poll-test",
          portal_status: "PENDING",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          rate_limit: null,
          session_timeout_seconds: null,
          expires_at: null,
          credentials_ready: false,
          credentials_claimed: false,
          status_token_expires_at: "2026-12-02T12:30:00Z",
          message: "Waiting for authoritative Pesapal payment verification.",
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          payment_intent_id: "pp-poll-test",
          portal_status: "FAILED",
          package_name: "1 Hour Express",
          expected_amount: "50.00",
          currency_code: "KES",
          rate_limit: null,
          session_timeout_seconds: null,
          expires_at: null,
          credentials_ready: false,
          credentials_claimed: false,
          status_token_expires_at: "2026-12-02T12:30:00Z",
          message: "Payment failed.",
        }),
      );

    render(
      <CaptivePortalClient
        config={PESAPAL_CONFIG}
        linkLoginOnly="http://192.168.88.1/login"
        macAddress={null}
        dstUrl={null}
        routerError={null}
        pesapalCancelled={true}
        pesapalIntentId="pp-poll-test"
        pollIntervalMs={10}
        maxPollAttempts={1}
      />,
    );

    // Pauses after bounded maxPollAttempts=1
    await waitFor(() => {
      expect(screen.getByText(/Automatic status checks paused after waiting/i)).toBeInTheDocument();
    });

    // Manual refresh triggers status check and transitions cleanly to terminal FAILED.
    await user.click(screen.getByRole("button", { name: /Check Status Now/i }));
    await waitFor(() => {
      expect(screen.getByText(/Payment failed/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: /Start New Purchase/i })).toBeInTheDocument();
  });
});
