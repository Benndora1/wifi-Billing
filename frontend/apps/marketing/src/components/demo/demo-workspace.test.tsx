import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GuidedDemoWorkspace } from "@/components/demo/GuidedDemoWorkspace";
import { DEMO_STORAGE_KEY } from "@/lib/demo-store";

describe("GuidedDemoWorkspace (M12.11.4)", () => {
  const fetchSpy = vi.fn();

  beforeEach(() => {
    window.sessionStorage.clear();
    fetchSpy.mockReset();
    globalThis.fetch = fetchSpy;
  });

  it("renders persistent Synthetic Demo Mode banner and executes zero network calls across all 6 steps", async () => {
    const user = userEvent.setup();
    render(<GuidedDemoWorkspace />);

    expect(
      screen.getByText(/Synthetic Demo Mode — Isolated Illustrative Data/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Executive Overview & KPIs/i })).toBeInTheDocument();

    // Step 2: Create a synthetic Wi-Fi package
    await user.click(screen.getByRole("button", { name: /2\. Customers & Plans/i }));
    await user.type(screen.getByLabelText(/Package name/i), "Weekend Turbo");
    await user.click(screen.getByRole("button", { name: /Add Package to Demo/i }));
    expect(screen.getByText("Weekend Turbo")).toBeInTheDocument();

    // Step 3: Generate voucher batch & revoke one
    await user.click(screen.getByRole("button", { name: /3\. Vouchers/i }));
    await user.click(screen.getByRole("button", { name: /Generate Synthetic Codes/i }));
    expect(screen.getByText(/SN-VIP-2003/)).toBeInTheDocument();

    // Step 4: Verify newly created package appears in Captive Portal & redeem seeded voucher
    await user.click(screen.getByRole("button", { name: /4\. Captive Portal/i }));
    expect(screen.getByText("Weekend Turbo")).toBeInTheDocument();
    await user.type(screen.getByLabelText(/Test Voucher Redemption/i), "SN-DEMO-1001");
    await user.click(screen.getByRole("button", { name: /Redeem Synthetic Voucher/i }));
    expect(screen.getByText(/Voucher SN-DEMO-1001 .* activated/i)).toBeInTheDocument();

    // Step 5: Run synthetic router fleet health poll
    await user.click(screen.getByRole("button", { name: /5\. Network Fleet/i }));
    await user.click(screen.getByRole("button", { name: /Run Synthetic Health Poll/i }));
    expect(screen.getByText(/Synthetic poll completed just now/i)).toBeInTheDocument();

    // Step 6: Resolve reconciliation finding & resolve NOC incident
    await user.click(screen.getByRole("button", { name: /6\. Finance & NOC/i }));
    await user.click(screen.getAllByRole("button", { name: /Resolve Finding/i })[0]);
    await user.click(screen.getAllByRole("button", { name: /Resolve Incident/i })[0]);

    // Reset Demo must restore initial seed state completely
    await user.click(screen.getByRole("button", { name: /Reset Demo/i }));
    expect(screen.getByRole("heading", { name: /Executive Overview & KPIs/i })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /2\. Customers & Plans/i }));
    expect(screen.queryByText("Weekend Turbo")).not.toBeInTheDocument();

    // Strictly zero network requests throughout the entire demo sandbox
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(window.sessionStorage.getItem(DEMO_STORAGE_KEY)).not.toBeNull();
  });
});
