import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GuidedDemoWorkspace } from "@/components/demo/GuidedDemoWorkspace";
import {
  createInitialDemoState,
  DEMO_STORAGE_KEY,
  getDemoClientSnapshot,
  getDemoServerSnapshot,
  resetDemoState,
  resetDemoStoreForTests,
  subscribeDemoState,
  updateDemoState,
} from "@/lib/demo-store";

describe("GuidedDemoWorkspace & hydration-safe demo store (M12.11.4 / P2)", () => {
  const fetchSpy = vi.fn();

  beforeEach(() => {
    window.sessionStorage.clear();
    resetDemoStoreForTests();
    fetchSpy.mockReset();
    globalThis.fetch = fetchSpy;
  });

  it("provides a deterministic SSR server snapshot without reading sessionStorage and notifies subscribers on update/reset", () => {
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");

    const snap1 = getDemoServerSnapshot();
    const snap2 = getDemoServerSnapshot();
    expect(snap1).toBe(snap2);
    expect(snap1.activeStep).toBe(0);
    expect(getItemSpy).not.toHaveBeenCalled();

    const listener = vi.fn();
    const unsubscribe = subscribeDemoState(listener);

    // Persisted sessionStorage state is restored on client snapshot
    window.sessionStorage.setItem(
      DEMO_STORAGE_KEY,
      JSON.stringify({ ...createInitialDemoState(), activeStep: 4 }),
    );
    resetDemoStoreForTests();
    expect(getDemoClientSnapshot().activeStep).toBe(4);

    updateDemoState((prev) => ({ ...prev, activeStep: 3 }));
    expect(listener).toHaveBeenCalledTimes(1);
    expect(getDemoClientSnapshot().activeStep).toBe(3);

    resetDemoState();
    expect(listener).toHaveBeenCalledTimes(2);
    expect(getDemoClientSnapshot().activeStep).toBe(0);
    expect(window.sessionStorage.getItem(DEMO_STORAGE_KEY)).toBeNull();

    unsubscribe();
    getItemSpy.mockRestore();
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
    await user.click(screen.getByRole("tab", { name: /Redeem Voucher/i }));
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

  it("renders equivalent router fleet information in mobile cards (sm:hidden) and desktop table (sm:block) and updates both on poll", async () => {
    const user = userEvent.setup();
    render(<GuidedDemoWorkspace />);

    await user.click(screen.getByRole("button", { name: /5\. Network Fleet/i }));

    const mobileContainer = screen.getByTestId("router-fleet-mobile");
    const desktopContainer = screen.getByTestId("router-fleet-desktop");

    expect(mobileContainer).toHaveClass("sm:hidden");
    expect(desktopContainer).toHaveClass("hidden", "sm:block");

    // Verify full information parity for degraded router before poll
    for (const container of [mobileContainer, desktopContainer]) {
      expect(within(container).getByText("hEX-CBD-Hotspot-02")).toBeInTheDocument();
      expect(within(container).getByText("CBD Plaza")).toBeInTheDocument();
      expect(within(container).getByText("10.50.3.1")).toBeInTheDocument();
      expect(within(container).getByText("DEGRADED")).toBeInTheDocument();
      expect(within(container).getByText("87% / 79%")).toBeInTheDocument();
      expect(within(container).getByText("148 ms")).toBeInTheDocument();
      expect(within(container).getByText("41")).toBeInTheDocument();
    }

    // Health poll must update both mobile cards and desktop table identically
    await user.click(screen.getByRole("button", { name: /Run Synthetic Health Poll/i }));

    for (const container of [mobileContainer, desktopContainer]) {
      expect(within(container).queryByText("DEGRADED")).not.toBeInTheDocument();
      expect(within(container).getByText("49% / 79%")).toBeInTheDocument();
      expect(within(container).getByText("18 ms")).toBeInTheDocument();
    }
  });

  it("supports all 4 simulated M-Pesa checkout scenarios, Payment & Security Flow Inspector, cross-step consistency, and Reset with zero fetch calls", async () => {
    const user = userEvent.setup();
    render(<GuidedDemoWorkspace />);

    // Create a custom package in Step 2
    await user.click(screen.getByRole("button", { name: /2\. Customers & Plans/i }));
    await user.type(screen.getByLabelText(/Package name/i), "Demo Fiber Pass");
    await user.click(screen.getByRole("button", { name: /Add Package to Demo/i }));

    // Go to Step 4: Buy with M-Pesa tab
    await user.click(screen.getByRole("button", { name: /4\. Captive Portal/i }));
    expect(
      screen.getByRole("heading", { name: /Payment & Security Flow Inspector/i }),
    ).toBeInTheDocument();

    // Phone validation rejects invalid input
    await user.clear(screen.getByLabelText(/Demo Phone Number/i));
    await user.type(screen.getByLabelText(/Demo Phone Number/i), "invalid");
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/valid Kenyan/i);

    // 1. Happy Path using newly created Step 2 package
    await user.clear(screen.getByLabelText(/Demo Phone Number/i));
    await user.type(screen.getByLabelText(/Demo Phone Number/i), "0712345678");
    await user.click(screen.getByRole("radio", { name: /Demo Fiber Pass/i }));
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));

    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    await user.click(screen.getByRole("button", { name: /Queue Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Verify Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Claim Synthetic Credentials/i }));
    expect(screen.getByText(/Simulated Wi-Fi Connected/i)).toBeInTheDocument();

    // Verify Step 6 shows confirmed synthetic payment
    await user.click(screen.getByRole("button", { name: /View in Step 6/i }));
    expect(screen.getByText("SIM-WF-1001")).toBeInTheDocument();

    // 2. Ambiguous scenario
    await user.click(screen.getByRole("button", { name: /4\. Captive Portal/i }));
    await user.click(screen.getByRole("button", { name: /Run Another Checkout Scenario/i }));
    await user.selectOptions(screen.getByLabelText(/Demonstration Scenario/i), "AMBIGUOUS");
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    expect(screen.getByText(/Do not pay again yet\./i)).toBeInTheDocument();

    // 3. Lost claim response + Retry Wi-Fi Login recovery
    await user.click(screen.getByRole("button", { name: /Run Another Checkout Scenario/i }));
    await user.selectOptions(
      screen.getByLabelText(/Demonstration Scenario/i),
      "LOST_CLAIM_RESPONSE",
    );
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    await user.click(screen.getByRole("button", { name: /Queue Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Verify Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Claim Synthetic Credentials/i }));
    expect(screen.getByText(/Credential-Claim Response Lost/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Retry Wi-Fi Login/i }));
    expect(screen.getByText(/Simulated Wi-Fi Connected \(Recovered\)/i)).toBeInTheDocument();

    // 4. Failed payment + safe retry
    await user.click(screen.getByRole("button", { name: /Run Another Checkout Scenario/i }));
    await user.selectOptions(screen.getByLabelText(/Demonstration Scenario/i), "FAILED");
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    expect(screen.getByText(/Payment Failed \/ Cancelled/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Try Safe Retry/i }));
    expect(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i })).toBeInTheDocument();

    // Reset Demo restores everything cleanly & zero fetch calls occurred
    await user.click(screen.getByRole("button", { name: /Reset Demo/i }));
    expect(screen.getByRole("heading", { name: /Executive Overview & KPIs/i })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("enforces mobile-safe presentation for scenario select (L1), M-Pesa badge (L2), and viewport-neutral Flow Inspector copy (L3)", async () => {
    const user = userEvent.setup();
    render(<GuidedDemoWorkspace />);

    await user.click(screen.getByRole("button", { name: /4\. Captive Portal/i }));

    // L1: Native select preserved without display:block so native arrow stays inline on mobile
    const scenarioSelect = screen.getByLabelText(/Demonstration Scenario/i);
    expect(scenarioSelect.tagName).toBe("SELECT");
    expect(scenarioSelect).toHaveClass("h-9", "w-full");
    expect(scenarioSelect).not.toHaveClass("block");

    // L2: Full simulation disclaimer badge preserved on one line
    const mpesaBadge = screen.getByText("Simulated · Not Real M-Pesa");
    expect(mpesaBadge).toHaveClass("whitespace-nowrap", "shrink-0");

    // L3: Viewport-neutral Flow Inspector copy (no directional "on the left" wording)
    expect(
      screen.getByText(/Start any simulated M-Pesa scenario in the Captive Portal Simulator/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/on the left/i)).not.toBeInTheDocument();
  });

  it("synchronizes Business Intelligence dashboard with cross-step demo actions, supports filters and CSV export, and resets cleanly with zero fetch calls", async () => {
    const user = userEvent.setup();
    const createObjectUrlSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:mock-illustrative-csv");
    const revokeObjectUrlSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    render(<GuidedDemoWorkspace />);

    // 1. Create a custom package in Step 2 (KES 250)
    await user.click(screen.getByRole("button", { name: /2\. Customers & Plans/i }));
    await user.type(screen.getByLabelText(/Package name/i), "BI Fiber Pass");
    await user.click(screen.getByRole("button", { name: /Add Package to Demo/i }));

    // 2. Generate & redeem a voucher (Steps 3 & 4)
    await user.click(screen.getByRole("button", { name: /3\. Vouchers/i }));
    await user.click(screen.getByRole("button", { name: /Generate Synthetic Codes/i }));
    await user.click(screen.getByRole("button", { name: /4\. Captive Portal/i }));
    await user.click(screen.getByRole("tab", { name: /Redeem Voucher/i }));
    await user.type(screen.getByLabelText(/Test Voucher Redemption/i), "SN-DEMO-1001");
    await user.click(screen.getByRole("button", { name: /Redeem Synthetic Voucher/i }));

    // 3. Successful simulated checkout (BI Fiber Pass, KES 250)
    await user.click(screen.getByRole("tab", { name: /Buy with M-Pesa/i }));
    await user.click(screen.getByRole("radio", { name: /BI Fiber Pass/i }));
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    await user.click(screen.getByRole("button", { name: /Queue Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Verify Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Claim Synthetic Credentials/i }));

    // 4. Failed checkout + Safe Retry (must increment failed attempts without adding revenue)
    await user.click(screen.getByRole("button", { name: /Run Another Checkout Scenario/i }));
    await user.selectOptions(screen.getByLabelText(/Demonstration Scenario/i), "FAILED");
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    await user.click(screen.getByRole("button", { name: /Try Safe Retry/i }));

    // 5. Ambiguous checkout (increases reconciliation exposure, not confirmed revenue)
    await user.selectOptions(screen.getByLabelText(/Demonstration Scenario/i), "AMBIGUOUS");
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));

    // 6. Lost claim response + recovery (adds confirmed payment once, KES 250)
    await user.click(screen.getByRole("button", { name: /Run Another Checkout Scenario/i }));
    await user.selectOptions(
      screen.getByLabelText(/Demonstration Scenario/i),
      "LOST_CLAIM_RESPONSE",
    );
    await user.click(screen.getByRole("button", { name: /Simulate M-Pesa STK Push/i }));
    await user.click(screen.getByRole("button", { name: /Simulate Next Step/i }));
    await user.click(screen.getByRole("button", { name: /Queue Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Verify Synthetic Provisioning/i }));
    await user.click(screen.getByRole("button", { name: /Claim Synthetic Credentials/i }));
    await user.click(screen.getByRole("button", { name: /Retry Wi-Fi Login/i }));

    // 7. Poll router health in Step 5
    await user.click(screen.getByRole("button", { name: /5\. Network Fleet/i }));
    await user.click(screen.getByRole("button", { name: /Run Synthetic Health Poll/i }));

    // 8. Resolve an incident in Step 6
    await user.click(screen.getByRole("button", { name: /6\. Finance & NOC/i }));
    await user.click(screen.getAllByRole("button", { name: /Resolve Incident/i })[0]);

    // 9. Switch to Business Intelligence mode via Workspace Mode Toggle
    await user.click(screen.getByRole("tab", { name: /Business Intelligence/i }));
    expect(
      screen.getByText(/Illustrative Synthetic Analytics — Derived from Your Current Sandbox Session/i),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /Illustrative 7D synthetic revenue trend chart/i }),
    ).toBeInTheDocument();

    // Confirmed revenue = 750 seeded + 250 happy path + 250 lost-claim recovery = KES 1,250
    const kpiRegion = screen.getByRole("region", { name: /Executive KPIs/i });
    expect(within(kpiRegion).getByText("KES 1,250")).toBeInTheDocument();
    // Reconciliation exposure = 50 seeded + 250 ambiguous = KES 300
    expect(within(kpiRegion).getByText("KES 300")).toBeInTheDocument();
    // Fleet health updated to 3/3 Online
    expect(within(kpiRegion).getByText("3/3 Online")).toBeInTheDocument();

    // 10. Test timeframe & package filters + CSV export
    await user.click(screen.getByRole("button", { name: "30D" }));
    expect(
      screen.getByRole("img", { name: /Illustrative 30D synthetic revenue trend chart/i }),
    ).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/Package Filter/i), "BI Fiber Pass");
    expect(within(kpiRegion).getByText("KES 500")).toBeInTheDocument();
    expect(screen.getByText(/Package filter active: BI Fiber Pass/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Export Illustrative CSV/i }));
    expect(createObjectUrlSpy).toHaveBeenCalledTimes(1);
    expect(revokeObjectUrlSpy).toHaveBeenCalledTimes(1);

    // 11. Reset Demo restores initial baseline cleanly
    await user.click(screen.getByRole("button", { name: /Reset Demo/i }));
    expect(within(kpiRegion).getByText("KES 750")).toBeInTheDocument();
    expect(within(kpiRegion).getByText("KES 50")).toBeInTheDocument();
    expect(within(kpiRegion).getByText("2/3 Online")).toBeInTheDocument();

    // Switching back to Guided Operations preserves state and shows 6-step nav
    await user.click(screen.getByRole("tab", { name: /Guided Operations \(6 Steps\)/i }));
    expect(screen.getByRole("navigation", { name: /Guided demo steps/i })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();

    createObjectUrlSpy.mockRestore();
    revokeObjectUrlSpy.mockRestore();
  });

  it("satisfies M12.11.6-C1 UX & accessibility: mode-toggle tooltip (pointer + keyboard), responsive KPI cards, collapsible legend, zero SVG tab stops, and preserved tour state", async () => {
    const user = userEvent.setup();
    render(<GuidedDemoWorkspace />);

    // C1-UX-002: Mode toggle accessible name & tooltip on pointer + keyboard focus
    const modeTablist = screen.getByRole("tablist", {
      name: /Switch between Guided Demo and Business Intelligence views/i,
    });
    expect(modeTablist).toHaveAttribute("aria-describedby", "workspace-mode-tooltip");

    const tooltip = screen.getByRole("tooltip", { hidden: true });
    expect(tooltip).not.toBeVisible();

    await user.hover(modeTablist);
    expect(tooltip).toBeVisible();
    await user.unhover(modeTablist);
    expect(tooltip).not.toBeVisible();

    const biTab = screen.getByRole("tab", { name: /Business Intelligence/i });
    expect(biTab).toHaveClass("focus-visible:ring-2");
    fireEvent.focus(biTab);
    expect(tooltip).toBeVisible();
    fireEvent.keyDown(biTab, { key: "Escape" });
    expect(tooltip).not.toBeVisible();

    // Advance guided tour to Step 2 before switching to BI mode
    await user.click(screen.getByRole("button", { name: /2\. Customers & Plans/i }));
    expect(screen.getByRole("heading", { name: /Customers & Wi-Fi Packages/i })).toBeInTheDocument();

    await user.click(biTab);
    expect(tooltip).not.toBeVisible();
    expect(screen.getByRole("link", { name: /Back to Demo Overview/i })).toHaveAttribute("href", "/demo");
    expect(screen.getByRole("link", { name: /Pricing/i })).toHaveAttribute("href", "/pricing");

    // C1-UX-001: KPI cards wrap cleanly without forced single-line overflow and are non-interactive
    const kpiRegion = screen.getByRole("region", { name: /Executive KPIs/i });
    const revenueValue = within(kpiRegion).getByText("KES 750");
    expect(revenueValue).toHaveClass("break-words", "text-xl", "sm:text-2xl");
    expect(revenueValue.closest("div")).toHaveClass("min-w-0");
    expect(revenueValue.closest("div")).not.toHaveAttribute("tabindex");

    // C1-RESP-003: Collapsible legend toggle for narrow viewports with aria-expanded & focus ring
    const legendToggle = screen.getByRole("button", { name: /Show legend/i });
    expect(legendToggle).toHaveAttribute("aria-expanded", "false");
    expect(legendToggle).toHaveClass("focus-visible:ring-2", "min-[401px]:hidden");
    const legendId = legendToggle.getAttribute("aria-controls");
    expect(legendId).toBeTruthy();
    const legendList = document.getElementById(legendId!);
    expect(legendList).toHaveClass("hidden", "min-[401px]:flex");

    await user.click(legendToggle);
    expect(screen.getByRole("button", { name: /Hide legend/i })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(legendList).toHaveClass("flex", "flex-col");

    // C1-ACC-004: Static SVG chart exposes title/desc and creates zero unnecessary tab stops
    const chartSvg = screen.getByRole("img", {
      name: /Illustrative 7D synthetic revenue trend chart/i,
    });
    expect(chartSvg.querySelector("title")).toHaveTextContent(/Illustrative 7D Synthetic Revenue Trend/i);
    expect(chartSvg.querySelector("desc")).toBeTruthy();
    expect(chartSvg.querySelectorAll("[tabindex], [role='button']").length).toBe(0);

    // Switching back to Guided Operations preserves Step 2 active
    await user.click(screen.getByRole("tab", { name: /Guided Operations \(6 Steps\)/i }));
    expect(screen.getByRole("heading", { name: /Customers & Wi-Fi Packages/i })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
