import type { PublicPortalConfig } from "@wiflow/types";
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { buildSafeTelHref, buildSafeWhatsAppHref } from "@/lib/portal-api";

import CaptivePortalClient from "./portal-client";

const BASE_CONFIG: PublicPortalConfig = {
  tenant_slug: "savannah-hotspot",
  brand_name: "Savannah Fiber Hotspot",
  primary_color: "#0284C7",
  logo_url: null,
  portal_welcome_message: "Welcome to Savannah Fiber Wi-Fi.",
  support_email: "help@savannah.test",
  support_phone_e164: "+254712345678",
  currency_code: "KES",
  mpesa_enabled: true,
  pesapal_enabled: true,
  packages: [
    {
      id: "pkg-1",
      code: "HR1",
      name: "1 Hour Pass",
      description: "Quick browsing",
      package_type: "TIME_BASED",
      price: "35.00",
      currency_code: "KES",
      validity_minutes: 60,
      data_allowance_mb: null,
      is_unlimited: true,
      fair_usage_policy: "Standard FUP",
      concurrent_session_limit: 1,
      download_kbps: 8000,
      upload_kbps: 4000,
    },
    {
      id: "pkg-2",
      code: "WK2",
      name: "Weekly 2 Devices",
      description: "Share on phone and laptop",
      package_type: "TIME_BASED",
      price: "190.00",
      currency_code: "KES",
      validity_minutes: 10080,
      data_allowance_mb: null,
      is_unlimited: true,
      fair_usage_policy: "Standard FUP",
      concurrent_session_limit: 2,
      download_kbps: 12000,
      upload_kbps: 6000,
    },
  ],
};

describe("M14.9 Captive Portal UX Enhancement", () => {
  it("builds safe tel: and wa.me URLs and rejects invalid numbers", () => {
    expect(buildSafeTelHref("+254712345678")).toBe("tel:+254712345678");
    expect(buildSafeWhatsAppHref("+254712345678")).toBe("https://wa.me/254712345678");
    expect(buildSafeTelHref("0712345678")).toBe("tel:+254712345678");
    expect(buildSafeTelHref("javascript:alert(1)")).toBeNull();
    expect(buildSafeWhatsAppHref("")).toBeNull();
    expect(buildSafeWhatsAppHref(null)).toBeNull();
  });

  it("renders sticky ISP header with Call, WhatsApp, and Device MAC when configured, and omits support links when missing", () => {
    const { unmount } = render(
      <CaptivePortalClient
        config={BASE_CONFIG}
        linkLoginOnly={null}
        macAddress="AA:BB:CC:DD:EE:FF"
        dstUrl={null}
        routerError={null}
      />,
    );

    expect(screen.getByRole("heading", { name: "Savannah Fiber Hotspot" })).toBeInTheDocument();
    expect(screen.getByText(/Device AA:BB:CC:DD:EE:FF/)).toBeInTheDocument();

    const callLink = screen.getByRole("link", { name: /Call support at \+254712345678/i });
    expect(callLink).toHaveAttribute("href", "tel:+254712345678");

    const waLink = screen.getByRole("link", { name: /WhatsApp support at \+254712345678/i });
    expect(waLink).toHaveAttribute("href", "https://wa.me/254712345678");
    expect(waLink).toHaveAttribute("rel", "noopener noreferrer");
    unmount();

    // Missing support phone must NOT render fake Call/WhatsApp links
    render(
      <CaptivePortalClient
        config={{ ...BASE_CONFIG, support_phone_e164: null }}
        linkLoginOnly={null}
        macAddress={null}
        dstUrl={null}
        routerError={null}
      />,
    );
    expect(screen.queryByRole("link", { name: /Call support/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /WhatsApp support/i })).not.toBeInTheDocument();
  });

  it("renders 2-column mobile / 3-column desktop grid with actual API package values and no unimplemented actions", async () => {
    const user = userEvent.setup();
    render(
      <CaptivePortalClient
        config={BASE_CONFIG}
        linkLoginOnly={null}
        macAddress={null}
        dstUrl={null}
        routerError={null}
      />,
    );

    const grid = screen.getByRole("radiogroup", { name: "Wi-Fi packages" });
    expect(grid.className).toContain("grid-cols-2");
    expect(grid.className).toContain("sm:grid-cols-3");

    expect(within(grid).getByText("KES 35.00")).toBeInTheDocument();
    expect(within(grid).getByText("KES 190.00")).toBeInTheDocument();
    expect(screen.getByText("↓ 12 Mbps / ↑ 6 Mbps")).toBeInTheDocument();
    expect(screen.getByText("2 devices")).toBeInTheDocument();

    // Deferred backend-dependent features must NOT be fabricated
    expect(screen.queryByText(/Login with Payment Reference/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/My Usage/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Connect Another Device/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Promo Code/i)).not.toBeInTheDocument();

    // Selecting second package updates checkout CTA
    await user.click(screen.getByRole("radio", { name: /Weekly 2 Devices/i }));
    expect(screen.getByRole("button", { name: /Pay KES 190\.00 with M-Pesa/i })).toBeInTheDocument();

    // Quick-action tab switches to Voucher flow
    await user.click(screen.getByRole("tab", { name: /Redeem Voucher/i }));
    expect(screen.getByRole("heading", { name: /Redeem a Voucher/i })).toBeInTheDocument();
  });

  it("shows Scroll to top button after scrolling and scrolls back to top on click", async () => {
    const user = userEvent.setup();
    const scrollToSpy = vi.spyOn(window, "scrollTo").mockImplementation(() => {});

    render(
      <CaptivePortalClient
        config={BASE_CONFIG}
        linkLoginOnly={null}
        macAddress={null}
        dstUrl={null}
        routerError={null}
      />,
    );

    expect(screen.queryByRole("button", { name: "Scroll to top" })).not.toBeInTheDocument();

    Object.defineProperty(window, "scrollY", { value: 320, configurable: true });
    fireEvent.scroll(window);

    const topBtn = screen.getByRole("button", { name: "Scroll to top" });
    expect(topBtn).toBeInTheDocument();
    await user.click(topBtn);
    expect(scrollToSpy).toHaveBeenCalledWith(expect.objectContaining({ top: 0 }));

    scrollToSpy.mockRestore();
  });
});
