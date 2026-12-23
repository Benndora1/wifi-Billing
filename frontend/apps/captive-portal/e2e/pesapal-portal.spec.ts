import { expect, test } from "@playwright/test";

const MOCK_API = "http://127.0.0.1:18081";

async function resetMockApi() {
  await fetch(`${MOCK_API}/_e2e/reset`, { method: "POST" });
}

async function setMockControl(patch: Record<string, unknown>) {
  await fetch(`${MOCK_API}/_e2e/control`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
}

async function getMockState(): Promise<{
  checkoutRequests: Array<{ slug: string; provider: string; body: Record<string, unknown> }>;
  mikrotikLogins: Array<{ username: string | null; password: string | null; dst: string | null }>;
  intentCount: number;
}> {
  const res = await fetch(`${MOCK_API}/_e2e/state`);
  return (await res.json()) as {
    checkoutRequests: Array<{ slug: string; provider: string; body: Record<string, unknown> }>;
    mikrotikLogins: Array<{ username: string | null; password: string | null; dst: string | null }>;
    intentCount: number;
  };
}

test.describe("Captive Portal Real-Browser E2E (M13.5)", () => {
  test.beforeEach(async () => {
    await resetMockApi();
  });

  test("full Pesapal redirect-and-return journey: ignores forged params, polls PENDING -> CONFIRMED -> PROVISIONING -> ACTIVE, claims credentials, and submits MikroTik handoff", async ({
    page,
  }) => {
    const loginTarget = `${MOCK_API}/mikrotik-login`;
    const returnUrl = `http://127.0.0.1:3011/p/acme-wifi?pesapal_return=1&status=COMPLETED&paid=true&link-login-only=${encodeURIComponent(loginTarget)}&mac=AA:BB:CC:DD:EE:FF&dst=${encodeURIComponent("https://example.com")}`;

    // Intercept the real browser navigation to Pesapal's approved hosted checkout origin.
    await page.route("https://cybqa.pesapal.com/**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "text/html; charset=utf-8",
        body: `<!doctype html><html><body>
          <h1>Mock Pesapal Hosted Checkout</h1>
          <a id="complete-pay" href="${returnUrl}">Complete Payment on Pesapal</a>
        </body></html>`,
      });
    });

    await setMockControl({
      statusQueue: ["PENDING", "CONFIRMED", "PROVISIONING", "ACTIVE"],
    });

    // 1. Open captive portal with MikroTik parameters.
    await page.goto(
      `/p/acme-wifi?link-login-only=${encodeURIComponent(loginTarget)}&mac=AA:BB:CC:DD:EE:FF&dst=${encodeURIComponent("https://example.com")}`,
    );
    await expect(page.getByRole("heading", { name: "Acme Hotspot E2E" })).toBeVisible();

    // 2-4. Select 24 Hour Unlimited package, select Pesapal, enter billing email.
    await page.getByRole("radio", { name: /24 Hour Unlimited/i }).click();
    await page.getByRole("radio", { name: /^Pesapal$/i }).click();
    await page.getByLabel(/Email address/i).fill("browser-e2e@example.com");

    // 5-6. Submit checkout -> verify browser navigates to approved Pesapal origin.
    await page.getByRole("button", { name: /Pay KES 150\.00 with Pesapal/i }).click();
    await page.waitForURL(/^https:\/\/cybqa\.pesapal\.com\//);
    await expect(page.getByRole("heading", { name: "Mock Pesapal Hosted Checkout" })).toBeVisible();

    // Verify browser did NOT send callback_url or cancellation_url in checkout payload.
    const midState = await getMockState();
    expect(midState.checkoutRequests).toHaveLength(1);
    expect(midState.checkoutRequests[0].body).not.toHaveProperty("callback_url");
    expect(midState.checkoutRequests[0].body).not.toHaveProperty("cancellation_url");

    // 7-8. Simulate Pesapal return WITH forged ?status=COMPLETED&paid=true query params.
    await page.click("#complete-pay");
    await page.waitForURL(/\/p\/acme-wifi\?pesapal_return=1/);

    // Must NOT immediately claim Wi-Fi Ready on return; starts in authoritative PENDING check.
    await expect(page.getByText(/Payment Verified — Wi-Fi Ready/i)).toHaveCount(0);

    // 9-13. Server-side transitions PENDING -> CONFIRMED -> PROVISIONING -> ACTIVE -> claim -> MikroTik POST.
    await page.waitForURL(`${MOCK_API}/mikrotik-login`, { timeout: 25_000 });
    await expect(page.getByRole("heading", { name: "MikroTik Hotspot Connected" })).toBeVisible();

    const finalState = await getMockState();
    expect(finalState.mikrotikLogins).toHaveLength(1);
    expect(finalState.mikrotikLogins[0].username).toMatch(/^hs_acme-wifi_/);
    expect(finalState.mikrotikLogins[0].password).toMatch(/^pw_/);
  });

  test("blocks unapproved redirect origin and keeps browser on captive portal", async ({ page }) => {
    await setMockControl({ forceUntrustedRedirect: true });

    await page.goto("/p/acme-wifi");
    await page.getByRole("radio", { name: /^Pesapal$/i }).click();
    await page.getByLabel(/Phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i }).click();

    await expect(
      page.getByRole("alert").filter({ hasText: /could not be verified/i }),
    ).toBeVisible();
    expect(page.url()).toContain("http://127.0.0.1:3011/p/acme-wifi");
  });

  test("handles interrupted checkout, browser refresh during return, forged return in fresh tab, and cross-tenant isolation", async ({
    page,
    context,
  }) => {
    const cancelReturnUrl = "http://127.0.0.1:3011/p/acme-wifi?pesapal_cancelled=1";

    await page.route("https://cybqa.pesapal.com/**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "text/html; charset=utf-8",
        body: `<!doctype html><html><body><a id="cancel-pay" href="${cancelReturnUrl}">Cancel</a></body></html>`,
      });
    });

    await setMockControl({ statusQueue: ["PENDING", "PENDING", "FAILED"] });

    await page.goto("/p/acme-wifi");
    await page.getByRole("radio", { name: /^Pesapal$/i }).click();
    await page.getByLabel(/Phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i }).click();
    await page.waitForURL(/^https:\/\/cybqa\.pesapal\.com\//);

    // Return via cancellation URL -> browser refresh during pending -> transitions to FAILED.
    await page.click("#cancel-pay");
    await page.waitForURL(/pesapal_cancelled=1/);
    await page.reload();
    await expect(page.getByText(/Payment failed or expired/i)).toBeVisible({ timeout: 15_000 });

    // Cross-tenant isolation: navigating to /p/other-isp?pesapal_return=1 cannot reuse acme-wifi session.
    await page.goto("/p/other-isp?pesapal_return=1&status=COMPLETED&paid=true");
    await expect(page.getByText(/could not restore your checkout session/i)).toBeVisible();
    await expect(page.getByText(/Wi-Fi Ready/i)).toHaveCount(0);

    // Fresh tab with forged return URL never grants access.
    const freshPage = await context.newPage();
    await freshPage.goto("/p/acme-wifi?pesapal_return=1&status=COMPLETED&paid=true");
    await expect(freshPage.getByText(/could not restore your checkout session/i)).toBeVisible();
    await expect(freshPage.getByText(/Wi-Fi Ready/i)).toHaveCount(0);
    await freshPage.close();
  });

  test("prevents duplicate checkout submission on double click and preserves M-Pesa STK Push journey", async ({
    page,
  }) => {
    const loginTarget = `${MOCK_API}/mikrotik-login`;
    await setMockControl({ checkoutDelayMs: 400, statusQueue: ["ACTIVE"] });

    await page.route("https://cybqa.pesapal.com/**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "text/html; charset=utf-8",
        body: "<!doctype html><html><body><h1>Pesapal Redirected</h1></body></html>",
      });
    });

    await page.goto("/p/acme-wifi");
    await page.getByRole("radio", { name: /^Pesapal$/i }).click();
    await page.getByLabel(/Phone number/i).fill("0712345678");
    const payBtn = page.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i });
    await payBtn.dblclick();
    await page.waitForURL(/^https:\/\/cybqa\.pesapal\.com\//);

    const dupState = await getMockState();
    expect(dupState.checkoutRequests.filter((r) => r.provider === "PESAPAL")).toHaveLength(1);

    // M-Pesa STK Push regression in real Chrome.
    await resetMockApi();
    await setMockControl({ statusQueue: ["PROVISIONING", "ACTIVE"] });
    await page.goto(`/p/acme-wifi?link-login-only=${encodeURIComponent(loginTarget)}`);
    await page.getByLabel(/M-Pesa phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }).click();
    await page.waitForURL(`${MOCK_API}/mikrotik-login`, { timeout: 20_000 });
    await expect(page.getByRole("heading", { name: "MikroTik Hotspot Connected" })).toBeVisible();
  });
});
