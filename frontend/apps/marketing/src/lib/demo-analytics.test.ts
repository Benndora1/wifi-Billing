import { beforeEach, describe, expect, it } from "vitest";

import {
  formatIllustrativeAnalyticsCsv,
  ILLUSTRATIVE_REVENUE_BASELINES,
  INITIAL_SEEDED_CONFIRMED_KES,
  selectCustomerAnalytics,
  selectNetworkAnalytics,
  selectOperationsAnalytics,
  selectRevenueAnalytics,
  selectWorkspaceKpis,
} from "@/lib/demo-analytics";
import {
  advanceDemoMpesaPayment,
  clearActiveDemoSimulation,
  createInitialDemoState,
  DEMO_STORAGE_KEY,
  getDemoClientSnapshot,
  initiateDemoMpesaPayment,
  resetDemoState,
  resetDemoStoreForTests,
  transitionDemoMpesaPayment,
  updateDemoState,
} from "@/lib/demo-store";

describe("demo-analytics pure selectors, fixtures & failed-attempt counter (M12.11.6-B)", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    resetDemoStoreForTests();
  });

  it("computes confirmed revenue strictly from CONFIRMED payments, excludes ambiguous/failed, deduplicates IDs, and never counts package creation", () => {
    const base = createInitialDemoState();
    const kpis = selectWorkspaceKpis(base);
    expect(kpis.confirmedKes).toBe(750);
    expect(INITIAL_SEEDED_CONFIRMED_KES).toBe(750);
    expect(kpis.confirmedPaymentCount).toBe(2);
    expect(kpis.reconciliationExposureKes).toBe(50);
    expect(kpis.reconciliationPaymentCount).toBe(1);
    expect(kpis.failedPaymentAttempts).toBe(0);

    // Adding a package adds KES 0 revenue
    const withNewPkg = {
      ...base,
      packages: [
        {
          id: "pkg-custom-99",
          name: "Ultra Fiber 50 Mbps",
          priceKes: 4500,
          validityLabel: "30 days",
          speedLabel: "50 Mbps",
          fupLabel: "Unlimited",
        },
        ...base.packages,
      ],
    };
    const revAfterPkg = selectRevenueAnalytics(withNewPkg);
    expect(revAfterPkg.confirmedKes).toBe(750);
    expect(revAfterPkg.liveDeltaKes).toBe(0);
    const customRow = revAfterPkg.packageBreakdown.find(
      (r) => r.packageName === "Ultra Fiber 50 Mbps",
    );
    expect(customRow?.confirmedKes).toBe(0);

    // Duplicate payment IDs must never be double-counted
    const withDupPayment = {
      ...base,
      payments: [base.payments[0], ...base.payments],
    };
    expect(selectWorkspaceKpis(withDupPayment).confirmedKes).toBe(750);
    expect(selectRevenueAnalytics(withDupPayment).confirmedCount).toBe(2);
  });

  it("keeps historical baseline fixtures immutable, computes live delta without double counting, and restores exact baseline on reset", () => {
    const initial7d = selectRevenueAnalytics(getDemoClientSnapshot(), {
      timeframe: "7D",
      packageName: "ALL",
    });
    expect(initial7d.trendSeries).toHaveLength(7);
    expect(initial7d.liveDeltaKes).toBe(0);
    const initialToday = initial7d.trendSeries[initial7d.trendSeries.length - 1];
    expect(initialToday.isCurrentPeriod).toBe(true);
    expect(initialToday.liveDeltaKes).toBe(0);
    expect(initialToday.totalKes).toBe(initialToday.baselineKes);

    // Complete a confirmed KES 150 simulated checkout
    initiateDemoMpesaPayment({
      packageId: "pkg-24h",
      rawPhone: "0712345678",
      scenario: "HAPPY_PATH",
    });
    advanceDemoMpesaPayment(); // CONFIRMED

    const updated7d = selectRevenueAnalytics(getDemoClientSnapshot(), {
      timeframe: "7D",
      packageName: "ALL",
    });
    expect(updated7d.confirmedKes).toBe(900);
    expect(updated7d.liveDeltaKes).toBe(150);

    // Prior buckets stay identical; only current period adds the +150 live delta
    for (let i = 0; i < 6; i++) {
      expect(updated7d.trendSeries[i].totalKes).toBe(
        ILLUSTRATIVE_REVENUE_BASELINES["7D"][i].baselineKes,
      );
      expect(updated7d.trendSeries[i].liveDeltaKes).toBe(0);
    }
    const updatedToday = updated7d.trendSeries[6];
    expect(updatedToday.baselineKes).toBe(750);
    expect(updatedToday.liveDeltaKes).toBe(150);
    expect(updatedToday.totalKes).toBe(900);

    // 30D and 6M timeframes also reflect exact live delta on current bucket only
    const updated30d = selectRevenueAnalytics(getDemoClientSnapshot(), {
      timeframe: "30D",
      packageName: "ALL",
    });
    expect(updated30d.trendSeries).toHaveLength(4);
    expect(updated30d.trendSeries[3].liveDeltaKes).toBe(150);

    const updated6m = selectRevenueAnalytics(getDemoClientSnapshot(), {
      timeframe: "6M",
      packageName: "ALL",
    });
    expect(updated6m.trendSeries).toHaveLength(6);
    expect(updated6m.trendSeries[5].liveDeltaKes).toBe(150);

    // Package filter does not fabricate per-package historical trends
    const pkgFiltered = selectRevenueAnalytics(getDemoClientSnapshot(), {
      timeframe: "7D",
      packageName: "24 Hour Unlimited",
    });
    expect(pkgFiltered.isPackageFiltered).toBe(true);
    expect(pkgFiltered.trendSeries).toEqual([]);
    expect(pkgFiltered.confirmedKes).toBe(300); // 150 seeded + 150 live

    // Reset restores exact baseline
    resetDemoState();
    const afterReset = selectRevenueAnalytics(getDemoClientSnapshot(), {
      timeframe: "7D",
      packageName: "ALL",
    });
    expect(afterReset.confirmedKes).toBe(750);
    expect(afterReset.liveDeltaKes).toBe(0);
    expect(afterReset.trendSeries[6].totalKes).toBe(750);
  });

  it("tracks failedPaymentAttempts idempotently across safe retries, excludes failed attempts from revenue, and resets cleanly", () => {
    // Legacy sessionStorage without failedPaymentAttempts must hydrate safely to 0
    const legacy = createInitialDemoState() as unknown as Record<string, unknown>;
    delete legacy.failedPaymentAttempts;
    delete legacy.countedFailedSimIds;
    window.sessionStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(legacy));
    resetDemoStoreForTests();
    expect(getDemoClientSnapshot().failedPaymentAttempts).toBe(0);

    // 1st failed checkout
    initiateDemoMpesaPayment({
      packageId: "pkg-1h",
      rawPhone: "0744111222",
      scenario: "FAILED",
    });
    advanceDemoMpesaPayment(); // FAILED
    expect(getDemoClientSnapshot().failedPaymentAttempts).toBe(1);
    expect(selectWorkspaceKpis(getDemoClientSnapshot()).confirmedKes).toBe(750);

    // Repeated invalid transition on same FAILED simulation must not increment again
    expect(() => transitionDemoMpesaPayment("FAILED")).toThrow();
    expect(getDemoClientSnapshot().failedPaymentAttempts).toBe(1);

    // Safe retry clears activeSimulation but preserves cumulative counter
    clearActiveDemoSimulation();
    expect(getDemoClientSnapshot().activeSimulation).toBeNull();
    expect(getDemoClientSnapshot().failedPaymentAttempts).toBe(1);

    // 2nd failed checkout increments to 2
    initiateDemoMpesaPayment({
      packageId: "pkg-24h",
      rawPhone: "0744111333",
      scenario: "FAILED",
    });
    advanceDemoMpesaPayment(); // FAILED
    expect(getDemoClientSnapshot().failedPaymentAttempts).toBe(2);
    expect(selectRevenueAnalytics(getDemoClientSnapshot()).confirmedKes).toBe(750);

    // Reset restores to 0
    resetDemoState();
    expect(getDemoClientSnapshot().failedPaymentAttempts).toBe(0);
    expect(getDemoClientSnapshot().countedFailedSimIds).toEqual([]);
  });

  it("derives customer, voucher, network snapshot, and operations analytics deterministically and handles empty datasets safely", () => {
    const base = createInitialDemoState();
    const cust = selectCustomerAnalytics(base);
    expect(cust.totalCustomers).toBe(4);
    expect(cust.activeCustomers).toBe(3);
    expect(cust.suspendedCustomers).toBe(1);
    expect(cust.registeredCustomers).toBe(3);
    expect(cust.guestCustomers).toBe(1);
    expect(cust.vouchers).toEqual({
      total: 3,
      available: 2,
      redeemed: 1,
      revoked: 0,
      redemptionRatePct: 33.3,
    });

    const net = selectNetworkAnalytics(base);
    expect(net.onlineRouters).toBe(2);
    expect(net.degradedRouters).toBe(1);
    expect(net.totalActiveSessions).toBe(197);

    const ops = selectOperationsAnalytics(base);
    expect(ops.incidents.open).toBe(1);
    expect(ops.incidents.acknowledged).toBe(1);
    expect(ops.incidents.suppressed).toBe(0);
    expect(ops.incidents.resolved).toBe(0);
    expect(ops.findings.open).toBe(2);
    expect(ops.findings.exposureKes).toBe(50);

    // Empty state safety
    const emptyState = {
      ...base,
      customers: [],
      packages: [],
      vouchers: [],
      routers: [],
      payments: [],
      findings: [],
      incidents: [],
    };
    expect(selectWorkspaceKpis(emptyState).confirmedKes).toBe(0);
    expect(selectNetworkAnalytics(emptyState).avgCpuPct).toBe(0);
    expect(selectCustomerAnalytics(emptyState).vouchers.redemptionRatePct).toBe(0);
    expect(formatIllustrativeAnalyticsCsv(emptyState)).toContain("ILLUSTRATIVE SYNTHETIC DATA");
  });

  it("generates properly escaped illustrative CSV with zero phone numbers or credentials", () => {
    updateDemoState((prev) => ({
      ...prev,
      ispBrandName: 'SafariNet, "Demo" Wi-Fi',
    }));
    const csv = formatIllustrativeAnalyticsCsv(getDemoClientSnapshot(), {
      timeframe: "30D",
      packageName: "ALL",
    });

    expect(csv).toContain("ILLUSTRATIVE SYNTHETIC DATA");
    expect(csv).toContain('"SafariNet, ""Demo"" Wi-Fi"');
    expect(csv).toContain("Timeframe Filter,30D");
    expect(csv).toContain("Confirmed Synthetic Revenue,750");
    // Must never leak phone numbers or hotspot credentials
    expect(csv).not.toContain("+254");
    expect(csv).not.toContain("sim-pass-");
  });
});
