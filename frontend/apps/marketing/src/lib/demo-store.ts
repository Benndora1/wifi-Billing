export interface DemoCustomer {
  id: string;
  fullName: string;
  phone: string;
  type: "REGISTERED" | "GUEST";
  status: "ACTIVE" | "SUSPENDED";
  activePackage: string;
}

export interface DemoPackage {
  id: string;
  name: string;
  priceKes: number;
  validityLabel: string;
  speedLabel: string;
  fupLabel: string;
}

export interface DemoVoucher {
  code: string;
  packageName: string;
  status: "AVAILABLE" | "REDEEMED" | "REVOKED";
  createdAt: string;
}

export interface DemoRouter {
  id: string;
  name: string;
  site: string;
  nasIp: string;
  status: "ONLINE" | "DEGRADED";
  cpuPct: number;
  memoryPct: number;
  latencyMs: number;
  activeSessions: number;
}

export interface DemoPayment {
  id: string;
  receipt: string;
  customerName: string;
  phone: string;
  packageName: string;
  amountKes: number;
  status: "CONFIRMED" | "RECONCILIATION_REQUIRED";
  timeLabel: string;
}

export interface DemoReconciliationFinding {
  id: string;
  ruleCode: string;
  severity: "HIGH" | "MEDIUM";
  summary: string;
  status: "OPEN" | "RESOLVED";
}

export interface DemoIncident {
  id: string;
  title: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM";
  source: string;
  status: "OPEN" | "ACKNOWLEDGED" | "SUPPRESSED" | "RESOLVED";
  detectedLabel: string;
}

export interface DemoWorkspaceState {
  ispBrandName: string;
  tenantSlug: string;
  activeStep: number;
  customers: DemoCustomer[];
  packages: DemoPackage[];
  vouchers: DemoVoucher[];
  routers: DemoRouter[];
  payments: DemoPayment[];
  findings: DemoReconciliationFinding[];
  incidents: DemoIncident[];
  lastPollLabel: string;
}

export const DEMO_STORAGE_KEY = "wiflow_demo_sandbox_v1";

export const DEMO_STEPS = [
  { id: 0, short: "1. Overview", title: "Executive Overview & KPIs" },
  { id: 1, short: "2. Customers & Plans", title: "Customers & Wi-Fi Packages" },
  { id: 2, short: "3. Vouchers", title: "Voucher Batch Management" },
  { id: 3, short: "4. Captive Portal", title: "Customer Captive Portal Preview" },
  { id: 4, short: "5. Network Fleet", title: "MikroTik Fleet & Sessions" },
  { id: 5, short: "6. Finance & NOC", title: "Payments, Reconciliation & NOC" },
] as const;

export function createInitialDemoState(): DemoWorkspaceState {
  return {
    ispBrandName: "SafariNet Demo Wi-Fi",
    tenantSlug: "demo-safari-wifi",
    activeStep: 0,
    customers: [
      {
        id: "cust-1",
        fullName: "David Kamau",
        phone: "+254712340001",
        type: "REGISTERED",
        status: "ACTIVE",
        activePackage: "Monthly Home 15 Mbps",
      },
      {
        id: "cust-2",
        fullName: "Grace Wanjiku",
        phone: "+254722890002",
        type: "REGISTERED",
        status: "ACTIVE",
        activePackage: "7-Day Family Pass",
      },
      {
        id: "cust-3",
        fullName: "Portal Guest 4821",
        phone: "+254701554821",
        type: "GUEST",
        status: "ACTIVE",
        activePackage: "24 Hour Unlimited",
      },
      {
        id: "cust-4",
        fullName: "Samuel Otieno",
        phone: "+254798120004",
        type: "REGISTERED",
        status: "SUSPENDED",
        activePackage: "Monthly Home 15 Mbps",
      },
    ],
    packages: [
      {
        id: "pkg-1h",
        name: "1 Hour Express",
        priceKes: 50,
        validityLabel: "60 min",
        speedLabel: "10 Mbps down / 5 Mbps up",
        fupLabel: "Unlimited (FUP)",
      },
      {
        id: "pkg-24h",
        name: "24 Hour Unlimited",
        priceKes: 150,
        validityLabel: "24 hrs",
        speedLabel: "15 Mbps down / 8 Mbps up",
        fupLabel: "Unlimited (FUP)",
      },
      {
        id: "pkg-7d",
        name: "7-Day Family Pass",
        priceKes: 600,
        validityLabel: "7 days",
        speedLabel: "20 Mbps down / 10 Mbps up",
        fupLabel: "Up to 3 devices",
      },
      {
        id: "pkg-30d",
        name: "Monthly Home 15 Mbps",
        priceKes: 2500,
        validityLabel: "30 days",
        speedLabel: "15 Mbps symmetric",
        fupLabel: "Unlimited residential",
      },
    ],
    vouchers: [
      {
        code: "SN-DEMO-1001",
        packageName: "1 Hour Express",
        status: "AVAILABLE",
        createdAt: "Seeded batch",
      },
      {
        code: "SN-DEMO-1002",
        packageName: "24 Hour Unlimited",
        status: "AVAILABLE",
        createdAt: "Seeded batch",
      },
      {
        code: "SN-DEMO-1003",
        packageName: "24 Hour Unlimited",
        status: "REDEEMED",
        createdAt: "Seeded batch",
      },
    ],
    routers: [
      {
        id: "rtr-1",
        name: "RB5009-Westlands-01",
        site: "Westlands Hub",
        nasIp: "10.50.1.1",
        status: "ONLINE",
        cpuPct: 28,
        memoryPct: 44,
        latencyMs: 9,
        activeSessions: 64,
      },
      {
        id: "rtr-2",
        name: "CCR2004-Kilimani-01",
        site: "Kilimani Estate",
        nasIp: "10.50.2.1",
        status: "ONLINE",
        cpuPct: 35,
        memoryPct: 51,
        latencyMs: 12,
        activeSessions: 92,
      },
      {
        id: "rtr-3",
        name: "hEX-CBD-Hotspot-02",
        site: "CBD Plaza",
        nasIp: "10.50.3.1",
        status: "DEGRADED",
        cpuPct: 87,
        memoryPct: 79,
        latencyMs: 148,
        activeSessions: 41,
      },
    ],
    payments: [
      {
        id: "pay-1",
        receipt: "SIM-RKT9A102",
        customerName: "Portal Guest 4821",
        phone: "+254701554821",
        packageName: "24 Hour Unlimited",
        amountKes: 150,
        status: "CONFIRMED",
        timeLabel: "4 min ago",
      },
      {
        id: "pay-2",
        receipt: "SIM-RKT9A098",
        customerName: "Grace Wanjiku",
        phone: "+254722890002",
        packageName: "7-Day Family Pass",
        amountKes: 600,
        status: "CONFIRMED",
        timeLabel: "22 min ago",
      },
      {
        id: "pay-3",
        receipt: "SIM-PENDING-01",
        customerName: "Portal Guest 7730",
        phone: "+254710447730",
        packageName: "1 Hour Express",
        amountKes: 50,
        status: "RECONCILIATION_REQUIRED",
        timeLabel: "41 min ago",
      },
    ],
    findings: [
      {
        id: "find-1",
        ruleCode: "PAYMENT_LATE_CALLBACK",
        severity: "HIGH",
        summary: "Ambiguous Daraja response on SIM-PENDING-01 requires operator verification.",
        status: "OPEN",
      },
      {
        id: "find-2",
        ruleCode: "RADIUS_STALE_SESSION",
        severity: "MEDIUM",
        summary: "1 stale accounting session on hEX-CBD-Hotspot-02 flagged for cleanup.",
        status: "OPEN",
      },
    ],
    incidents: [
      {
        id: "inc-1",
        title: "High CPU & Latency on hEX-CBD-Hotspot-02",
        severity: "HIGH",
        source: "Network Fleet Monitor",
        status: "OPEN",
        detectedLabel: "11 min ago",
      },
      {
        id: "inc-2",
        title: "Elevated Daraja Callback Delay (>30s)",
        severity: "MEDIUM",
        source: "Payment Outbox Monitor",
        status: "ACKNOWLEDGED",
        detectedLabel: "38 min ago",
      },
    ],
    lastPollLabel: "Just seeded (synthetic telemetry)",
  };
}

export function loadDemoState(): DemoWorkspaceState {
  if (typeof window === "undefined") return createInitialDemoState();
  try {
    const raw = window.sessionStorage.getItem(DEMO_STORAGE_KEY);
    if (!raw) return createInitialDemoState();
    const parsed = JSON.parse(raw) as Partial<DemoWorkspaceState>;
    if (!parsed || !Array.isArray(parsed.packages) || !Array.isArray(parsed.routers)) {
      return createInitialDemoState();
    }
    return { ...createInitialDemoState(), ...parsed };
  } catch {
    return createInitialDemoState();
  }
}

export function saveDemoState(state: DemoWorkspaceState): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(state));
  } catch {
    // Ignore storage quota or private-mode errors
  }
}

export function clearDemoState(): DemoWorkspaceState {
  const fresh = createInitialDemoState();
  if (typeof window !== "undefined") {
    try {
      window.sessionStorage.removeItem(DEMO_STORAGE_KEY);
    } catch {
      // Ignore storage errors
    }
  }
  return fresh;
}

// ---------------------------------------------------------------------------
// Hydration-safe per-tab external store for React `useSyncExternalStore`
// ---------------------------------------------------------------------------

const SERVER_DEMO_SNAPSHOT: DemoWorkspaceState = createInitialDemoState();
let clientDemoSnapshot: DemoWorkspaceState | null = null;
const demoStoreListeners = new Set<() => void>();

function notifyDemoListeners(): void {
  for (const listener of demoStoreListeners) {
    listener();
  }
}

export function subscribeDemoState(listener: () => void): () => void {
  demoStoreListeners.add(listener);
  return () => {
    demoStoreListeners.delete(listener);
  };
}

export function getDemoServerSnapshot(): DemoWorkspaceState {
  return SERVER_DEMO_SNAPSHOT;
}

export function getDemoClientSnapshot(): DemoWorkspaceState {
  if (typeof window === "undefined") {
    return SERVER_DEMO_SNAPSHOT;
  }
  if (clientDemoSnapshot === null) {
    clientDemoSnapshot = loadDemoState();
  }
  return clientDemoSnapshot;
}

export function updateDemoState(
  updater: (prev: DemoWorkspaceState) => DemoWorkspaceState,
): DemoWorkspaceState {
  const next = updater(getDemoClientSnapshot());
  clientDemoSnapshot = next;
  saveDemoState(next);
  notifyDemoListeners();
  return next;
}

export function resetDemoState(): DemoWorkspaceState {
  const fresh = clearDemoState();
  clientDemoSnapshot = fresh;
  notifyDemoListeners();
  return fresh;
}

/** Reset cached client snapshot in unit tests so each test starts from clean sessionStorage. */
export function resetDemoStoreForTests(): void {
  clientDemoSnapshot = null;
}
