import {
  createInitialDemoState,
  type DemoPayment,
  type DemoRouter,
  type DemoWorkspaceState,
} from "@/lib/demo-store";

export type AnalyticsTimeframe = "7D" | "30D" | "6M";

export interface AnalyticsFilters {
  timeframe: AnalyticsTimeframe;
  packageName: string; // "ALL" or exact package name
}

export const DEFAULT_ANALYTICS_FILTERS: Readonly<AnalyticsFilters> = {
  timeframe: "7D",
  packageName: "ALL",
};

export interface IllustrativeBaselinePoint {
  readonly id: string;
  readonly label: string;
  readonly baselineKes: number;
  readonly isCurrentPeriod: boolean;
}

/**
 * Immutable deterministic illustrative baselines for historical timeframes.
 * Historical timestamps do not exist in DemoWorkspaceState; only the final
 * current-period bucket reflects live synthetic deltas from the active session.
 */
export const ILLUSTRATIVE_REVENUE_BASELINES: Readonly<
  Record<AnalyticsTimeframe, readonly IllustrativeBaselinePoint[]>
> = Object.freeze({
  "7D": Object.freeze([
    Object.freeze({ id: "7d-1", label: "Day -6", baselineKes: 1450, isCurrentPeriod: false }),
    Object.freeze({ id: "7d-2", label: "Day -5", baselineKes: 1800, isCurrentPeriod: false }),
    Object.freeze({ id: "7d-3", label: "Day -4", baselineKes: 1650, isCurrentPeriod: false }),
    Object.freeze({ id: "7d-4", label: "Day -3", baselineKes: 2150, isCurrentPeriod: false }),
    Object.freeze({ id: "7d-5", label: "Day -2", baselineKes: 2400, isCurrentPeriod: false }),
    Object.freeze({ id: "7d-6", label: "Day -1", baselineKes: 1950, isCurrentPeriod: false }),
    Object.freeze({ id: "7d-now", label: "Today", baselineKes: 750, isCurrentPeriod: true }),
  ]),
  "30D": Object.freeze([
    Object.freeze({ id: "30d-1", label: "Wk 1", baselineKes: 11200, isCurrentPeriod: false }),
    Object.freeze({ id: "30d-2", label: "Wk 2", baselineKes: 12850, isCurrentPeriod: false }),
    Object.freeze({ id: "30d-3", label: "Wk 3", baselineKes: 13400, isCurrentPeriod: false }),
    Object.freeze({ id: "30d-now", label: "Current Wk", baselineKes: 4200, isCurrentPeriod: true }),
  ]),
  "6M": Object.freeze([
    Object.freeze({ id: "6m-1", label: "M-5", baselineKes: 42500, isCurrentPeriod: false }),
    Object.freeze({ id: "6m-2", label: "M-4", baselineKes: 46800, isCurrentPeriod: false }),
    Object.freeze({ id: "6m-3", label: "M-3", baselineKes: 49200, isCurrentPeriod: false }),
    Object.freeze({ id: "6m-4", label: "M-2", baselineKes: 53400, isCurrentPeriod: false }),
    Object.freeze({ id: "6m-5", label: "M-1", baselineKes: 57100, isCurrentPeriod: false }),
    Object.freeze({ id: "6m-now", label: "Current", baselineKes: 18500, isCurrentPeriod: true }),
  ]),
});

const INITIAL_SEED_STATE = createInitialDemoState();

function deduplicatePayments(payments: readonly DemoPayment[]): DemoPayment[] {
  const seen = new Set<string>();
  const unique: DemoPayment[] = [];
  for (const payment of payments) {
    if (seen.has(payment.id)) continue;
    seen.add(payment.id);
    unique.push(payment);
  }
  return unique;
}

export const INITIAL_SEEDED_CONFIRMED_KES: number = deduplicatePayments(
  INITIAL_SEED_STATE.payments,
)
  .filter((p) => p.status === "CONFIRMED")
  .reduce((sum, p) => sum + p.amountKes, 0);

export interface WorkspaceKpis {
  totalSessions: number;
  onlineRouters: number;
  degradedRouters: number;
  totalRouters: number;
  publishedPackages: number;
  availableVouchers: number;
  confirmedKes: number;
  confirmedPaymentCount: number;
  reconciliationExposureKes: number;
  reconciliationPaymentCount: number;
  failedPaymentAttempts: number;
  totalCustomers: number;
  activeCustomers: number;
  suspendedCustomers: number;
  openFindings: number;
  resolvedFindings: number;
  openIncidents: number;
  resolvedIncidents: number;
  openOpsItems: number;
}

/**
 * Shared executive KPI selector consumed by BOTH the 6-step Guided Overview
 * and the Business Intelligence dashboard to guarantee zero KPI drift.
 */
export function selectWorkspaceKpis(state: DemoWorkspaceState): WorkspaceKpis {
  const uniquePayments = deduplicatePayments(state.payments);
  const confirmedPayments = uniquePayments.filter((p) => p.status === "CONFIRMED");
  const reconPayments = uniquePayments.filter((p) => p.status === "RECONCILIATION_REQUIRED");

  const totalSessions = state.routers.reduce((sum, r) => sum + r.activeSessions, 0);
  const onlineRouters = state.routers.filter((r) => r.status === "ONLINE").length;
  const degradedRouters = state.routers.filter((r) => r.status === "DEGRADED").length;
  const availableVouchers = state.vouchers.filter((v) => v.status === "AVAILABLE").length;

  const confirmedKes = confirmedPayments.reduce((sum, p) => sum + p.amountKes, 0);
  const reconciliationExposureKes = reconPayments.reduce((sum, p) => sum + p.amountKes, 0);

  const activeCustomers = state.customers.filter((c) => c.status === "ACTIVE").length;
  const suspendedCustomers = state.customers.filter((c) => c.status === "SUSPENDED").length;

  const openFindings = state.findings.filter((f) => f.status === "OPEN").length;
  const resolvedFindings = state.findings.filter((f) => f.status === "RESOLVED").length;
  const openIncidents = state.incidents.filter((i) => i.status !== "RESOLVED").length;
  const resolvedIncidents = state.incidents.filter((i) => i.status === "RESOLVED").length;

  return {
    totalSessions,
    onlineRouters,
    degradedRouters,
    totalRouters: state.routers.length,
    publishedPackages: state.packages.length,
    availableVouchers,
    confirmedKes,
    confirmedPaymentCount: confirmedPayments.length,
    reconciliationExposureKes,
    reconciliationPaymentCount: reconPayments.length,
    failedPaymentAttempts: state.failedPaymentAttempts ?? 0,
    totalCustomers: state.customers.length,
    activeCustomers,
    suspendedCustomers,
    openFindings,
    resolvedFindings,
    openIncidents,
    resolvedIncidents,
    openOpsItems: openFindings + openIncidents,
  };
}

export interface RevenueTrendPoint {
  id: string;
  label: string;
  baselineKes: number;
  liveDeltaKes: number;
  totalKes: number;
  isCurrentPeriod: boolean;
}

export interface PackageRevenueRow {
  packageName: string;
  confirmedKes: number;
  confirmedCount: number;
  sharePct: number;
}

export interface RevenueAnalytics {
  timeframe: AnalyticsTimeframe;
  packageFilter: string;
  isPackageFiltered: boolean;
  confirmedKes: number;
  confirmedCount: number;
  reconciliationExposureKes: number;
  reconciliationCount: number;
  failedPaymentAttempts: number;
  liveDeltaKes: number;
  trendSeries: RevenueTrendPoint[];
  packageBreakdown: PackageRevenueRow[];
  paymentOutcomes: {
    confirmed: number;
    reconciliationRequired: number;
    failedAttempts: number;
    totalObserved: number;
  };
}

export function selectRevenueAnalytics(
  state: DemoWorkspaceState,
  filters: AnalyticsFilters = DEFAULT_ANALYTICS_FILTERS,
): RevenueAnalytics {
  const isPackageFiltered = filters.packageName !== "ALL";
  const allUniquePayments = deduplicatePayments(state.payments);

  const filteredPayments = isPackageFiltered
    ? allUniquePayments.filter((p) => p.packageName === filters.packageName)
    : allUniquePayments;

  const confirmedPayments = filteredPayments.filter((p) => p.status === "CONFIRMED");
  const reconPayments = filteredPayments.filter((p) => p.status === "RECONCILIATION_REQUIRED");

  const confirmedKes = confirmedPayments.reduce((sum, p) => sum + p.amountKes, 0);
  const reconciliationExposureKes = reconPayments.reduce((sum, p) => sum + p.amountKes, 0);

  // Live delta is computed relative to the initial seeded confirmed revenue for all packages
  const allConfirmedKes = allUniquePayments
    .filter((p) => p.status === "CONFIRMED")
    .reduce((sum, p) => sum + p.amountKes, 0);
  const liveDeltaKes = Math.max(0, allConfirmedKes - INITIAL_SEEDED_CONFIRMED_KES);

  // Historical baseline trends are only defined for all packages combined (no invented per-package history)
  const baselinePoints = ILLUSTRATIVE_REVENUE_BASELINES[filters.timeframe];
  const trendSeries: RevenueTrendPoint[] = isPackageFiltered
    ? []
    : baselinePoints.map((pt) => {
        const delta = pt.isCurrentPeriod ? liveDeltaKes : 0;
        return {
          id: pt.id,
          label: pt.label,
          baselineKes: pt.baselineKes,
          liveDeltaKes: delta,
          totalKes: pt.baselineKes + delta,
          isCurrentPeriod: pt.isCurrentPeriod,
        };
      });

  // Package-level breakdown strictly from CONFIRMED payments
  const byPkg = new Map<string, { confirmedKes: number; confirmedCount: number }>();
  for (const pkg of state.packages) {
    if (!isPackageFiltered || pkg.name === filters.packageName) {
      byPkg.set(pkg.name, { confirmedKes: 0, confirmedCount: 0 });
    }
  }
  for (const payment of confirmedPayments) {
    const existing = byPkg.get(payment.packageName) ?? { confirmedKes: 0, confirmedCount: 0 };
    existing.confirmedKes += payment.amountKes;
    existing.confirmedCount += 1;
    byPkg.set(payment.packageName, existing);
  }

  const packageBreakdown: PackageRevenueRow[] = Array.from(byPkg.entries())
    .map(([packageName, stats]) => ({
      packageName,
      confirmedKes: stats.confirmedKes,
      confirmedCount: stats.confirmedCount,
      sharePct:
        confirmedKes > 0 ? Math.round((stats.confirmedKes / confirmedKes) * 1000) / 10 : 0,
    }))
    .sort((a, b) => b.confirmedKes - a.confirmedKes || a.packageName.localeCompare(b.packageName));

  const failedPaymentAttempts = state.failedPaymentAttempts ?? 0;
  const totalObserved =
    confirmedPayments.length +
    reconPayments.length +
    (isPackageFiltered ? 0 : failedPaymentAttempts);

  return {
    timeframe: filters.timeframe,
    packageFilter: filters.packageName,
    isPackageFiltered,
    confirmedKes,
    confirmedCount: confirmedPayments.length,
    reconciliationExposureKes,
    reconciliationCount: reconPayments.length,
    failedPaymentAttempts,
    liveDeltaKes,
    trendSeries,
    packageBreakdown,
    paymentOutcomes: {
      confirmed: confirmedPayments.length,
      reconciliationRequired: reconPayments.length,
      failedAttempts: isPackageFiltered ? 0 : failedPaymentAttempts,
      totalObserved,
    },
  };
}

export interface CustomerPackageRow {
  packageName: string;
  activeCount: number;
  totalCount: number;
  sharePct: number;
}

export interface CustomerAnalytics {
  packageFilter: string;
  totalCustomers: number;
  activeCustomers: number;
  suspendedCustomers: number;
  registeredCustomers: number;
  guestCustomers: number;
  packageDistribution: CustomerPackageRow[];
  vouchers: {
    total: number;
    available: number;
    redeemed: number;
    revoked: number;
    redemptionRatePct: number;
  };
}

export function selectCustomerAnalytics(
  state: DemoWorkspaceState,
  filters: Pick<AnalyticsFilters, "packageName"> = DEFAULT_ANALYTICS_FILTERS,
): CustomerAnalytics {
  const isPackageFiltered = filters.packageName !== "ALL";
  const customers = isPackageFiltered
    ? state.customers.filter((c) => c.activePackage === filters.packageName)
    : state.customers;

  const activeCustomers = customers.filter((c) => c.status === "ACTIVE").length;
  const suspendedCustomers = customers.filter((c) => c.status === "SUSPENDED").length;
  const registeredCustomers = customers.filter((c) => c.type === "REGISTERED").length;
  const guestCustomers = customers.filter((c) => c.type === "GUEST").length;

  const pkgCounts = new Map<string, { activeCount: number; totalCount: number }>();
  for (const c of customers) {
    const entry = pkgCounts.get(c.activePackage) ?? { activeCount: 0, totalCount: 0 };
    entry.totalCount += 1;
    if (c.status === "ACTIVE") entry.activeCount += 1;
    pkgCounts.set(c.activePackage, entry);
  }

  const packageDistribution: CustomerPackageRow[] = Array.from(pkgCounts.entries())
    .map(([packageName, counts]) => ({
      packageName,
      activeCount: counts.activeCount,
      totalCount: counts.totalCount,
      sharePct:
        activeCustomers > 0
          ? Math.round((counts.activeCount / activeCustomers) * 1000) / 10
          : 0,
    }))
    .sort((a, b) => b.activeCount - a.activeCount || a.packageName.localeCompare(b.packageName));

  const vouchers = isPackageFiltered
    ? state.vouchers.filter((v) => v.packageName === filters.packageName)
    : state.vouchers;
  const available = vouchers.filter((v) => v.status === "AVAILABLE").length;
  const redeemed = vouchers.filter((v) => v.status === "REDEEMED").length;
  const revoked = vouchers.filter((v) => v.status === "REVOKED").length;
  const totalVouchers = vouchers.length;

  return {
    packageFilter: filters.packageName,
    totalCustomers: customers.length,
    activeCustomers,
    suspendedCustomers,
    registeredCustomers,
    guestCustomers,
    packageDistribution,
    vouchers: {
      total: totalVouchers,
      available,
      redeemed,
      revoked,
      redemptionRatePct:
        totalVouchers > 0 ? Math.round((redeemed / totalVouchers) * 1000) / 10 : 0,
    },
  };
}

export interface NetworkAnalytics {
  totalRouters: number;
  onlineRouters: number;
  degradedRouters: number;
  totalActiveSessions: number;
  avgCpuPct: number;
  avgMemoryPct: number;
  avgLatencyMs: number;
  lastPollLabel: string;
  routers: DemoRouter[];
}

export function selectNetworkAnalytics(state: DemoWorkspaceState): NetworkAnalytics {
  const count = state.routers.length;
  const onlineRouters = state.routers.filter((r) => r.status === "ONLINE").length;
  const degradedRouters = state.routers.filter((r) => r.status === "DEGRADED").length;
  const totalActiveSessions = state.routers.reduce((sum, r) => sum + r.activeSessions, 0);

  const avgCpuPct =
    count > 0 ? Math.round(state.routers.reduce((s, r) => s + r.cpuPct, 0) / count) : 0;
  const avgMemoryPct =
    count > 0 ? Math.round(state.routers.reduce((s, r) => s + r.memoryPct, 0) / count) : 0;
  const avgLatencyMs =
    count > 0 ? Math.round(state.routers.reduce((s, r) => s + r.latencyMs, 0) / count) : 0;

  return {
    totalRouters: count,
    onlineRouters,
    degradedRouters,
    totalActiveSessions,
    avgCpuPct,
    avgMemoryPct,
    avgLatencyMs,
    lastPollLabel: state.lastPollLabel,
    routers: state.routers.map((r) => ({ ...r })),
  };
}

export interface OperationsAnalytics {
  incidents: {
    total: number;
    open: number;
    acknowledged: number;
    suppressed: number;
    resolved: number;
    activeCount: number;
    bySeverity: {
      CRITICAL: number;
      HIGH: number;
      MEDIUM: number;
    };
  };
  findings: {
    total: number;
    open: number;
    resolved: number;
    bySeverity: {
      HIGH: number;
      MEDIUM: number;
    };
    exposureKes: number;
  };
}

export function selectOperationsAnalytics(state: DemoWorkspaceState): OperationsAnalytics {
  const openInc = state.incidents.filter((i) => i.status === "OPEN").length;
  const ackInc = state.incidents.filter((i) => i.status === "ACKNOWLEDGED").length;
  const supInc = state.incidents.filter((i) => i.status === "SUPPRESSED").length;
  const resInc = state.incidents.filter((i) => i.status === "RESOLVED").length;

  const uniquePayments = deduplicatePayments(state.payments);
  const exposureKes = uniquePayments
    .filter((p) => p.status === "RECONCILIATION_REQUIRED")
    .reduce((sum, p) => sum + p.amountKes, 0);

  return {
    incidents: {
      total: state.incidents.length,
      open: openInc,
      acknowledged: ackInc,
      suppressed: supInc,
      resolved: resInc,
      activeCount: openInc + ackInc + supInc,
      bySeverity: {
        CRITICAL: state.incidents.filter((i) => i.severity === "CRITICAL").length,
        HIGH: state.incidents.filter((i) => i.severity === "HIGH").length,
        MEDIUM: state.incidents.filter((i) => i.severity === "MEDIUM").length,
      },
    },
    findings: {
      total: state.findings.length,
      open: state.findings.filter((f) => f.status === "OPEN").length,
      resolved: state.findings.filter((f) => f.status === "RESOLVED").length,
      bySeverity: {
        HIGH: state.findings.filter((f) => f.severity === "HIGH").length,
        MEDIUM: state.findings.filter((f) => f.severity === "MEDIUM").length,
      },
      exposureKes,
    },
  };
}

function escapeCsvCell(value: string | number): string {
  const str = String(value);
  if (/[",\r\n]/.test(str)) {
    return `"${str.replaceAll('"', '""')}"`;
  }
  return str;
}

function csvRow(cells: (string | number)[]): string {
  return cells.map(escapeCsvCell).join(",");
}

/**
 * Generate a client-side illustrative CSV report derived strictly from pure selectors.
 * Contains zero phone numbers, zero personal identifiers, and zero claim credentials.
 */
export function formatIllustrativeAnalyticsCsv(
  state: DemoWorkspaceState,
  filters: AnalyticsFilters = DEFAULT_ANALYTICS_FILTERS,
): string {
  const kpis = selectWorkspaceKpis(state);
  const revenue = selectRevenueAnalytics(state, filters);
  const customers = selectCustomerAnalytics(state, filters);
  const network = selectNetworkAnalytics(state);
  const ops = selectOperationsAnalytics(state);

  const lines: string[] = [
    csvRow(["NOTICE", "ILLUSTRATIVE SYNTHETIC DATA — NOT REAL CUSTOMER OR PAYMENT DATA"]),
    csvRow(["Workspace", state.ispBrandName]),
    csvRow(["Timeframe Filter", filters.timeframe]),
    csvRow(["Package Filter", filters.packageName]),
    "",
    csvRow(["Section", "Metric", "Value", "Unit / Notes"]),
    csvRow(["Revenue", "Confirmed Synthetic Revenue", revenue.confirmedKes, "KES (CONFIRMED only)"]),
    csvRow(["Revenue", "Confirmed Payment Count", revenue.confirmedCount, "transactions"]),
    csvRow(["Revenue", "Reconciliation Exposure", revenue.reconciliationExposureKes, "KES (excluded from revenue)"]),
    csvRow(["Revenue", "Reconciliation Pending Count", revenue.reconciliationCount, "transactions"]),
    csvRow(["Revenue", "Failed Payment Attempts (Session)", kpis.failedPaymentAttempts, "attempts (non-revenue)"]),
    csvRow(["Revenue", "Current Period Live Delta", revenue.liveDeltaKes, "KES above seeded baseline"]),
    csvRow(["Customers", "Total Accounts", customers.totalCustomers, "accounts"]),
    csvRow(["Customers", "Active Accounts", customers.activeCustomers, "accounts"]),
    csvRow(["Customers", "Suspended Accounts", customers.suspendedCustomers, "accounts (not churn)"]),
    csvRow(["Customers", "Registered Accounts", customers.registeredCustomers, "accounts"]),
    csvRow(["Customers", "Guest Accounts", customers.guestCustomers, "accounts"]),
    csvRow(["Vouchers", "Available Vouchers", customers.vouchers.available, "codes"]),
    csvRow(["Vouchers", "Redeemed Vouchers", customers.vouchers.redeemed, "codes"]),
    csvRow(["Vouchers", "Revoked Vouchers", customers.vouchers.revoked, "codes"]),
    csvRow(["Network Snapshot", "Online Routers", network.onlineRouters, `of ${network.totalRouters} total`]),
    csvRow(["Network Snapshot", "Degraded Routers", network.degradedRouters, `of ${network.totalRouters} total`]),
    csvRow(["Network Snapshot", "Total Active Sessions", network.totalActiveSessions, "sessions"]),
    csvRow(["Network Snapshot", "Fleet Average CPU", network.avgCpuPct, "% snapshot"]),
    csvRow(["Network Snapshot", "Fleet Average Latency", network.avgLatencyMs, "ms snapshot"]),
    csvRow(["Operations", "Open Reconciliation Findings", ops.findings.open, `of ${ops.findings.total} total`]),
    csvRow(["Operations", "Active NOC Incidents", ops.incidents.activeCount, `${ops.incidents.resolved} resolved`]),
  ];

  if (revenue.packageBreakdown.length > 0) {
    lines.push("", csvRow(["Package Breakdown", "Confirmed Revenue (KES)", "Confirmed Count", "Share (%)"]));
    for (const row of revenue.packageBreakdown) {
      lines.push(csvRow([row.packageName, row.confirmedKes, row.confirmedCount, `${row.sharePct}%`]));
    }
  }

  return lines.join("\n");
}
