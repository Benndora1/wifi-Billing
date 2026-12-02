import { expect, test } from "@playwright/test";

test.describe("WiFlow Marketing & Interactive Demo E2E (Real Chrome)", () => {
  test("navigates marketing pages, verifies CTAs & legal links, and exercises mobile drawer", async ({
    page,
  }) => {
    const forbiddenRequests: string[] = [];
    page.on("request", (req) => {
      const url = req.url();
      if (
        url.includes("/api/v1/") ||
        url.includes("pesapal.com") ||
        url.includes("safaricom.co.ke")
      ) {
        forbiddenRequests.push(url);
      }
    });

    await page.goto("/");
    await expect(
      page.getByRole("heading", { name: /Run Your Entire Wi-Fi ISP Business/i }),
    ).toBeVisible();
    await expect(page.getByText(/M-Pesa Daraja & Pesapal API 3\.0/i)).toBeVisible();

    // Footer trust & legal links resolve cleanly
    await page.getByRole("link", { name: /Security & Isolation/i }).click();
    await page.waitForURL("**/security");
    await expect(
      page.getByRole("heading", { name: /Security & Multi-Tenant Isolation/i }),
    ).toBeVisible();

    await page.getByRole("link", { name: /Privacy Policy/i }).click();
    await page.waitForURL("**/privacy");
    await expect(page.getByRole("heading", { name: /Privacy Policy/i })).toBeVisible();

    await page.getByRole("link", { name: /Terms of Service/i }).click();
    await page.waitForURL("**/terms");
    await expect(page.getByRole("heading", { name: /Terms of Service/i })).toBeVisible();

    // Mobile navigation drawer at 375x812
    await page.setViewportSize({ width: 375, height: 812 });
    await page.goto("/");
    const menuBtn = page.getByRole("button", { name: /Open navigation menu/i });
    await menuBtn.click();
    await expect(page.getByRole("navigation", { name: /Mobile navigation/i })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("navigation", { name: /Mobile navigation/i })).toHaveCount(0);

    expect(forbiddenRequests).toEqual([]);
  });

  test("enters interactive demo, runs representative package creation & reset with zero live API/payment calls", async ({
    page,
  }) => {
    const forbiddenRequests: string[] = [];
    page.on("request", (req) => {
      const url = req.url();
      if (
        url.includes("/api/v1/") ||
        url.includes("pesapal.com") ||
        url.includes("safaricom.co.ke")
      ) {
        forbiddenRequests.push(url);
      }
    });

    // Entry via /demo CTA -> /demo/workspace
    await page.goto("/demo");
    await page.getByRole("link", { name: /Launch Interactive Console Demo/i }).click();
    await page.waitForURL("**/demo/workspace");

    // Clearly labelled synthetic demo mode banner
    await expect(page.getByText(/Synthetic Demo Mode — Isolated Illustrative Data/i)).toBeVisible();

    // Navigate to Step 2 (Customers & Plans) and create a synthetic package
    await page.getByRole("button", { name: /2\. Customers & Plans/i }).click();
    await page.getByLabel(/Package name/i).fill("Weekend Fiber Pass");
    await page.getByRole("button", { name: /Add Package to Demo/i }).click();
    await expect(page.getByText("Weekend Fiber Pass", { exact: true })).toBeVisible();

    // Reset demo restores deterministic initial state
    await page.getByRole("button", { name: /Reset Demo/i }).click();
    await expect(page.getByText(/Demo workspace reset to initial synthetic seed state/i)).toBeVisible();
    await expect(page.getByText("Weekend Fiber Pass", { exact: true })).toHaveCount(0);

    // Zero unintended live backend or payment-provider network calls
    expect(forbiddenRequests).toEqual([]);
  });
});
