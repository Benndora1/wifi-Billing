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
  voucherRequests: Array<{ slug: string; code: string; body: Record<string, unknown> }>;
  claimRequests: Array<{ slug: string; intentId: string }>;
  mikrotikLogins: Array<{ username: string | null; password: string | null; dst: string | null }>;
  intentCount: number;
}> {
  const res = await fetch(`${MOCK_API}/_e2e/state`);
  return (await res.json()) as {
    checkoutRequests: Array<{ slug: string; provider: string; body: Record<string, unknown> }>;
    voucherRequests: Array<{ slug: string; code: string; body: Record<string, unknown> }>;
    claimRequests: Array<{ slug: string; intentId: string }>;
    mikrotikLogins: Array<{ username: string | null; password: string | null; dst: string | null }>;
    intentCount: number;
  };
}

test.describe("Captive Portal M14.7 Subscriber Journeys (Real Chrome)", () => {
  test.beforeEach(async () => {
    await resetMockApi();
  });

  test("Journey A (M-Pesa): displays package specs, waits in PENDING with zero premature claims, then activates and completes MikroTik handoff", async ({
    page,
  }) => {
    const loginTarget = `${MOCK_API}/mikrotik-login`;
    await setMockControl({
      statusQueue: ["PENDING", "CONFIRMED", "PROVISIONING", "ACTIVE"],
    });

    await page.goto(
      `/p/acme-wifi?link-login-only=${encodeURIComponent(loginTarget)}&mac=AA:BB:CC:DD:EE:FF`,
    );

    // Verify package cards show download/upload speed pills and Selected state.
    await expect(page.getByText(/↓ 10 Mbps \/ ↑ 5 Mbps/)).toBeVisible();
    await page.getByRole("radio", { name: /24 Hour Unlimited/i }).click();
    await expect(page.getByText(/↓ 20 Mbps \/ ↑ 10 Mbps/)).toBeVisible();
    await expect(page.getByText("2 devices")).toBeVisible();

    await page.getByLabel(/M-Pesa phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 150\.00 with M-Pesa/i }).click();

    // Pending state displayed; credentials must NOT be claimed yet.
    await expect(page.getByText(/M-Pesa payment prompt sent/i)).toBeVisible();
    const pendingState = await getMockState();
    expect(pendingState.claimRequests).toHaveLength(0);
    // Client never sends price/amount to backend.
    expect(pendingState.checkoutRequests[0].body).not.toHaveProperty("price");
    expect(pendingState.checkoutRequests[0].body).not.toHaveProperty("amount");

    // Backend progresses to ACTIVE -> claim -> MikroTik login POST.
    await page.waitForURL(`${MOCK_API}/mikrotik-login`, { timeout: 25_000 });
    await expect(page.getByRole("heading", { name: "MikroTik Hotspot Connected" })).toBeVisible();

    const finalState = await getMockState();
    expect(finalState.claimRequests).toHaveLength(1);
    expect(finalState.mikrotikLogins).toHaveLength(1);
    expect(finalState.mikrotikLogins[0].username).toMatch(/^hs_acme-wifi_/);
  });

  test("Journey C (Interrupted Checkout & Duplicate Prevention): recovers Pesapal return after page refresh and prevents duplicate M-Pesa STK submission on double-click", async ({
    page,
  }) => {
    const loginTarget = `${MOCK_API}/mikrotik-login`;
    const returnUrl = `http://127.0.0.1:3011/p/acme-wifi?pesapal_return=1&link-login-only=${encodeURIComponent(loginTarget)}`;

    await page.route("https://cybqa.pesapal.com/**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "text/html; charset=utf-8",
        body: `<!doctype html><html><body><a id="return-now" href="${returnUrl}">Return</a></body></html>`,
      });
    });

    await setMockControl({ statusQueue: ["PENDING", "PENDING", "ACTIVE"] });
    await page.goto(`/p/acme-wifi?link-login-only=${encodeURIComponent(loginTarget)}`);
    await page.getByRole("radio", { name: /^Pesapal$/i }).click();
    await page.getByLabel(/Phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i }).click();
    await page.waitForURL(/^https:\/\/cybqa\.pesapal\.com\//);

    // Return to portal -> reload mid-verification -> recovers polling cleanly -> MikroTik handoff.
    await page.click("#return-now");
    await page.waitForURL(/pesapal_return=1/);
    await page.reload();
    await page.waitForURL(`${MOCK_API}/mikrotik-login`, { timeout: 25_000 });

    const pesapalState = await getMockState();
    expect(pesapalState.checkoutRequests.filter((r) => r.provider === "PESAPAL")).toHaveLength(1);
    expect(pesapalState.mikrotikLogins).toHaveLength(1);

    // Double-clicking M-Pesa Pay sends only ONE STK push request.
    await resetMockApi();
    await setMockControl({ checkoutDelayMs: 350, statusQueue: ["PENDING"] });
    await page.goto("/p/acme-wifi");
    await page.getByLabel(/M-Pesa phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }).dblclick();
    await expect(page.getByText(/M-Pesa payment prompt sent/i)).toBeVisible();

    const mpesaState = await getMockState();
    expect(mpesaState.checkoutRequests.filter((r) => r.provider === "MPESA")).toHaveLength(1);
  });

  test("Journey D (Security): rejects non-443 Pesapal port and untrusted hotspot handoff host without leaking credentials", async ({
    page,
  }) => {
    // 1. Non-standard port on approved Pesapal hostname must be blocked.
    await setMockControl({ forceNonStandardPortRedirect: true });
    await page.goto("/p/acme-wifi");
    await page.getByRole("radio", { name: /^Pesapal$/i }).click();
    await page.getByLabel(/Phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with Pesapal/i }).click();

    await expect(
      page.getByRole("alert").filter({ hasText: /could not be verified/i }),
    ).toBeVisible();
    expect(page.url()).toContain("/p/acme-wifi");

    // 2. Untrusted external link-login-only must NOT receive credentials POST.
    await resetMockApi();
    await setMockControl({ statusQueue: ["ACTIVE"] });
    await page.goto(
      `/p/acme-wifi?link-login-only=${encodeURIComponent("https://evil.attacker.test/steal")}`,
    );
    await page.getByLabel(/M-Pesa phone number/i).fill("0712345678");
    await page.getByRole("button", { name: /Pay KES 50\.00 with M-Pesa/i }).click();

    await expect(page.getByText(/No trusted local router login URL was detected/i)).toBeVisible({
      timeout: 15_000,
    });
    expect(page.url()).toContain("/p/acme-wifi");
    // Ensure plaintext password is never rendered or submitted to untrusted host.
    const bodyText = await page.locator("body").innerText();
    expect(bodyText).not.toMatch(/pw_[a-f0-9]{8}/);
  });

  test("Journey E (Voucher): handles invalid voucher, prevents duplicate submission on double-click, succeeds, and rejects already-redeemed voucher", async ({
    page,
  }) => {
    const loginTarget = `${MOCK_API}/mikrotik-login`;
    await setMockControl({ voucherDelayMs: 350 });

    await page.goto(`/p/acme-wifi?link-login-only=${encodeURIComponent(loginTarget)}`);
    await page.getByRole("tab", { name: /Redeem Voucher/i }).click();

    // 1. Invalid voucher displays authoritative server error.
    await page.getByLabel(/Voucher code/i).fill("WF-INVALID-999");
    await page.getByRole("button", { name: /Connect with Voucher/i }).click();
    await expect(
      page.getByRole("alert").filter({ hasText: /Invalid or expired voucher code/i }),
    ).toBeVisible();

    // 2. Valid voucher double-clicked -> only ONE redeem request sent -> MikroTik handoff completes.
    await page.getByLabel(/Voucher code/i).fill("WF-VALID-100");
    await page.getByRole("button", { name: /Connect with Voucher/i }).dblclick();
    await page.waitForURL(`${MOCK_API}/mikrotik-login`, { timeout: 15_000 });
    await expect(page.getByRole("heading", { name: "MikroTik Hotspot Connected" })).toBeVisible();

    const afterValid = await getMockState();
    expect(afterValid.voucherRequests.filter((r) => r.code === "WF-VALID-100")).toHaveLength(1);
    expect(afterValid.mikrotikLogins).toHaveLength(1);
    expect(afterValid.mikrotikLogins[0].username).toBe("vch_acme-wifi_100");

    // 3. Already-redeemed voucher displays server 409 error.
    await page.goto(`/p/acme-wifi?link-login-only=${encodeURIComponent(loginTarget)}`);
    await page.getByRole("tab", { name: /Redeem Voucher/i }).click();
    await page.getByLabel(/Voucher code/i).fill("WF-VALID-100");
    await page.getByRole("button", { name: /Connect with Voucher/i }).click();
    await expect(
      page.getByRole("alert").filter({ hasText: /already been redeemed/i }),
    ).toBeVisible();
  });

  test("M14.9 Mobile UX (375x812): renders sticky header Call/WhatsApp links and 2-column side-by-side package cards", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto("/p/acme-wifi?mac=AA:BB:CC:DD:EE:FF");

    await expect(page.getByRole("heading", { name: "Acme Hotspot E2E" })).toBeVisible();
    await expect(page.getByText(/Device AA:BB:CC:DD:EE:FF/)).toBeVisible();
    await expect(page.getByRole("link", { name: /Call support/i })).toHaveAttribute(
      "href",
      "tel:+254700000111",
    );
    await expect(page.getByRole("link", { name: /WhatsApp support/i })).toHaveAttribute(
      "href",
      "https://wa.me/254700000111",
    );

    const card1 = page.getByRole("radio", { name: /1 Hour Express/i });
    const card2 = page.getByRole("radio", { name: /24 Hour Unlimited/i });
    const box1 = await card1.boundingBox();
    const box2 = await card2.boundingBox();
    expect(box1).not.toBeNull();
    expect(box2).not.toBeNull();
    // Side-by-side 2-column layout on 375px mobile viewport
    expect(Math.abs((box1?.y ?? 0) - (box2?.y ?? 999))).toBeLessThan(8);
    expect((box2?.x ?? 0)).toBeGreaterThan((box1?.x ?? 0) + 100);
  });
});
