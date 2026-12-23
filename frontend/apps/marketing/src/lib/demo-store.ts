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
  linkedReference?: string;
}

export type DemoPaymentScenario =
  | "HAPPY_PATH"
  | "FAILED"
  | "AMBIGUOUS"
  | "LOST_CLAIM_RESPONSE";

export type DemoPaymentSimState =
  | "PENDING_CONFIRMATION"
  | "CONFIRMED"
  | "PROVISIONING"
  | "ACTIVE"
  | "CLAIMED"
  | "FAILED"
  | "RECONCILIATION_REQUIRED"
  | "CLAIM_RESPONSE_LOST"
  | "CLAIM_RECOVERED";

export interface DemoPaymentEvent {
  id: string;
  label: string;
  detail: string;
  concept:
    | "IDEMPOTENCY"
    | "TOKEN_SEPARATION"
    | "PAYMENT_VERIFICATION"
    | "PROVISIONING_GATE"
    | "CLAIM_RECOVERY"
    | "RECONCILIATION";
  timestampIso: string;
}

export interface DemoSyntheticCredentials {
  /** Strictly in-memory synthetic preview credentials; NEVER persisted to browser storage. */
  hotspotUsername: string;
  hotspotPassword: string;
  claimKey: string;
}

export interface DemoPaymentSimulation {
  id: string;
  reference: string;
  idempotencyKey: string;
  claimKey: string;
  scenario: DemoPaymentScenario;
  state: DemoPaymentSimState;
  phoneE164: string;
  packageSnapshot: DemoPackage;
  createdAtIso: string;
  updatedAtIso: string;
  sessionProvisioned: boolean;
  claimAttempts: number;
  events: DemoPaymentEvent[];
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
  nextSimSeq: number;
  activeSimulation: DemoPaymentSimulation | null;
  failedPaymentAttempts: number;
  countedFailedSimIds: string[];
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
    nextSimSeq: 1001,
    activeSimulation: null,
    failedPaymentAttempts: 0,
    countedFailedSimIds: [],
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
    const base = createInitialDemoState();
    return {
      ...base,
      ...parsed,
      failedPaymentAttempts:
        typeof parsed.failedPaymentAttempts === "number" &&
        Number.isFinite(parsed.failedPaymentAttempts) &&
        parsed.failedPaymentAttempts >= 0
          ? Math.floor(parsed.failedPaymentAttempts)
          : 0,
      countedFailedSimIds: Array.isArray(parsed.countedFailedSimIds)
        ? parsed.countedFailedSimIds.filter((id): id is string => typeof id === "string")
        : [],
    };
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
  inMemoryClaimCredentials.clear();
  const fresh = clearDemoState();
  clientDemoSnapshot = fresh;
  notifyDemoListeners();
  return fresh;
}

/** Reset cached client snapshot and in-memory credentials in unit tests. */
export function resetDemoStoreForTests(): void {
  inMemoryClaimCredentials.clear();
  clientDemoSnapshot = null;
}

// ---------------------------------------------------------------------------
// M12.11.5-A: Deterministic Synthetic M-Pesa Payment Simulation Engine
// (Strictly browser-only; zero network requests; credentials stay in memory only.)
// ---------------------------------------------------------------------------

export class InvalidDemoPhoneError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "InvalidDemoPhoneError";
  }
}

export class InvalidDemoPaymentTransitionError extends Error {
  constructor(fromState: DemoPaymentSimState, toState: DemoPaymentSimState) {
    super(`Invalid synthetic payment transition: ${fromState} -> ${toState}.`);
    this.name = "InvalidDemoPaymentTransitionError";
  }
}

export const ALLOWED_DEMO_PAYMENT_TRANSITIONS: Readonly<
  Record<DemoPaymentSimState, readonly DemoPaymentSimState[]>
> = {
  PENDING_CONFIRMATION: ["CONFIRMED", "FAILED", "RECONCILIATION_REQUIRED"],
  CONFIRMED: ["PROVISIONING"],
  PROVISIONING: ["ACTIVE"],
  ACTIVE: ["CLAIMED", "CLAIM_RESPONSE_LOST"],
  CLAIM_RESPONSE_LOST: ["CLAIM_RECOVERED"],
  CLAIMED: [],
  CLAIM_RECOVERED: [],
  FAILED: [],
  RECONCILIATION_REQUIRED: [],
};

/** Strictly in-memory synthetic credentials; never written to sessionStorage or localStorage. */
const inMemoryClaimCredentials = new Map<string, DemoSyntheticCredentials>();

/**
 * Normalize Kenyan mobile numbers (07xx, 01xx, 254xx, +254xx) and standard international
 * E.164 numbers (`^\+[1-9]\d{6,14}$`). Returns null if invalid.
 */
export function normalizeDemoPhone(raw: string): string | null {
  const compact = raw.replace(/[\s\-()]/g, "").trim();
  if (!compact) return null;

  let candidate = compact;
  if (/^0[17]\d{8}$/.test(compact)) {
    candidate = `+254${compact.slice(1)}`;
  } else if (/^254[17]\d{8}$/.test(compact)) {
    candidate = `+${compact}`;
  } else if (!compact.startsWith("+") && /^[1-9]\d{6,14}$/.test(compact)) {
    candidate = `+${compact}`;
  }

  return /^\+[1-9]\d{6,14}$/.test(candidate) ? candidate : null;
}

export function getInMemoryDemoCredentials(
  simulationId: string,
): DemoSyntheticCredentials | null {
  return inMemoryClaimCredentials.get(simulationId) ?? null;
}

function makeEvent(
  simId: string,
  seq: number,
  concept: DemoPaymentEvent["concept"],
  label: string,
  detail: string,
  nowIso: string,
): DemoPaymentEvent {
  return {
    id: `${simId}-ev-${seq}`,
    concept,
    label,
    detail,
    timestampIso: nowIso,
  };
}

export function initiateDemoMpesaPayment(input: {
  packageId: string;
  rawPhone: string;
  scenario: DemoPaymentScenario;
  idempotencyKey?: string;
}): DemoPaymentSimulation {
  const normalizedPhone = normalizeDemoPhone(input.rawPhone);
  if (!normalizedPhone) {
    throw new InvalidDemoPhoneError(
      "Enter a valid Kenyan (e.g. 0712345678) or E.164 (+254712345678) demo phone number.",
    );
  }

  const current = getDemoClientSnapshot();
  const existing = current.activeSimulation;
  if (
    existing &&
    input.idempotencyKey &&
    existing.idempotencyKey === input.idempotencyKey
  ) {
    // Idempotent replay: return existing synthetic transaction without duplicating records.
    return existing;
  }

  const pkg = current.packages.find((p) => p.id === input.packageId);
  if (!pkg) {
    throw new Error("Selected synthetic package was not found in the demo store.");
  }

  const nowIso = new Date().toISOString();
  const seq = current.nextSimSeq;
  const simId = `sim-${seq}`;
  const reference = `SIM-WF-${seq}`;
  const idempotencyKey = input.idempotencyKey?.trim() || `sim-idem-${seq}`;
  const claimKey = `sim-claim-${seq}`;

  const simulation: DemoPaymentSimulation = {
    id: simId,
    reference,
    idempotencyKey,
    claimKey,
    scenario: input.scenario,
    state: "PENDING_CONFIRMATION",
    phoneE164: normalizedPhone,
    packageSnapshot: { ...pkg },
    createdAtIso: nowIso,
    updatedAtIso: nowIso,
    sessionProvisioned: false,
    claimAttempts: 0,
    events: [
      makeEvent(
        simId,
        1,
        "IDEMPOTENCY",
        "Simulated STK Push Initiated",
        `Request locked with Idempotency-Key (${idempotencyKey}) for ${pkg.name} (KES ${pkg.priceKes}) to ${normalizedPhone}.`,
        nowIso,
      ),
      makeEvent(
        simId,
        2,
        "TOKEN_SEPARATION",
        "Separate Status & Claim Scopes Issued (Simulated)",
        "Status polling uses a read-only status scope; hotspot login uses a separate one-time claim scope kept out of browser storage.",
        nowIso,
      ),
    ],
  };

  updateDemoState((prev) => ({
    ...prev,
    nextSimSeq: prev.nextSimSeq + 1,
    activeSimulation: simulation,
  }));

  return simulation;
}

export function transitionDemoMpesaPayment(
  targetState: DemoPaymentSimState,
): DemoPaymentSimulation {
  const current = getDemoClientSnapshot();
  const sim = current.activeSimulation;
  if (!sim) {
    throw new Error("No active synthetic M-Pesa payment simulation to transition.");
  }

  const allowed = ALLOWED_DEMO_PAYMENT_TRANSITIONS[sim.state];
  if (!allowed.includes(targetState)) {
    throw new InvalidDemoPaymentTransitionError(sim.state, targetState);
  }

  const nowIso = new Date().toISOString();
  const nextEventSeq = sim.events.length + 1;
  let nextSim: DemoPaymentSimulation = {
    ...sim,
    state: targetState,
    updatedAtIso: nowIso,
  };

  if (targetState === "CONFIRMED") {
    const guestId = `cust-${sim.id}`;
    const paymentId = `pay-${sim.id}`;
    const guestName = `Demo Guest ${sim.phoneE164.slice(-4)}`;

    nextSim = {
      ...nextSim,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "PAYMENT_VERIFICATION",
          "Simulated Payment Settlement Verified",
          `Synthetic settlement confirmed for ${sim.reference} (KES ${sim.packageSnapshot.priceKes}); immutable ledger entry recorded before provisioning.`,
          nowIso,
        ),
      ],
    };

    updateDemoState((prev) => {
      const hasCustomer = prev.customers.some((c) => c.id === guestId);
      const hasPayment = prev.payments.some((p) => p.id === paymentId);
      return {
        ...prev,
        customers: hasCustomer
          ? prev.customers
          : [
              {
                id: guestId,
                fullName: guestName,
                phone: sim.phoneE164,
                type: "GUEST",
                status: "ACTIVE",
                activePackage: sim.packageSnapshot.name,
              },
              ...prev.customers,
            ],
        payments: hasPayment
          ? prev.payments
          : [
              {
                id: paymentId,
                receipt: sim.reference,
                customerName: guestName,
                phone: sim.phoneE164,
                packageName: sim.packageSnapshot.name,
                amountKes: sim.packageSnapshot.priceKes,
                status: "CONFIRMED",
                timeLabel: "Just now (simulated)",
              },
              ...prev.payments,
            ],
        activeSimulation: nextSim,
      };
    });
    return nextSim;
  }

  if (targetState === "PROVISIONING") {
    nextSim = {
      ...nextSim,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "PROVISIONING_GATE",
          "Simulated RADIUS Provisioning Queued",
          `Preparing synthetic hotspot speed policy (${sim.packageSnapshot.speedLabel}) and session validity (${sim.packageSnapshot.validityLabel}).`,
          nowIso,
        ),
      ],
    };
    updateDemoState((prev) => ({ ...prev, activeSimulation: nextSim }));
    return nextSim;
  }

  if (targetState === "ACTIVE") {
    if (!inMemoryClaimCredentials.has(sim.id)) {
      inMemoryClaimCredentials.set(sim.id, {
        hotspotUsername: `demo_${sim.reference.toLowerCase().replace(/[^a-z0-9]/g, "")}`,
        hotspotPassword: `sim-pass-${sim.id}`,
        claimKey: sim.claimKey,
      });
    }
    const shouldIncrementSession = !sim.sessionProvisioned;
    nextSim = {
      ...nextSim,
      sessionProvisioned: true,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "PROVISIONING_GATE",
          "Simulated Access Provisioned & Ready",
          "Synthetic provisioning verified. Hotspot access is now ready for one-time credential claim.",
          nowIso,
        ),
      ],
    };
    updateDemoState((prev) => ({
      ...prev,
      routers: shouldIncrementSession
        ? prev.routers.map((r, idx) =>
            idx === 0 ? { ...r, activeSessions: r.activeSessions + 1 } : r,
          )
        : prev.routers,
      activeSimulation: nextSim,
    }));
    return nextSim;
  }

  if (targetState === "CLAIMED") {
    nextSim = {
      ...nextSim,
      claimAttempts: sim.claimAttempts + 1,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "CLAIM_RECOVERY",
          "Simulated Credentials Claimed & Connected",
          "Ephemeral credentials delivered in memory only for simulated hotspot sign-in.",
          nowIso,
        ),
      ],
    };
    updateDemoState((prev) => ({ ...prev, activeSimulation: nextSim }));
    return nextSim;
  }

  if (targetState === "CLAIM_RESPONSE_LOST") {
    nextSim = {
      ...nextSim,
      claimAttempts: sim.claimAttempts + 1,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "CLAIM_RECOVERY",
          "Simulated Claim Response Interrupted",
          "Network dropped before the browser received credentials. Original claim key is preserved for safe one-time recovery without repeating payment.",
          nowIso,
        ),
      ],
    };
    updateDemoState((prev) => ({ ...prev, activeSimulation: nextSim }));
    return nextSim;
  }

  if (targetState === "CLAIM_RECOVERED") {
    nextSim = {
      ...nextSim,
      claimAttempts: sim.claimAttempts + 1,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "CLAIM_RECOVERY",
          "Original Credentials Recovered Safely",
          "Retry matched the original claim key and recovered the exact in-memory credentials without creating a duplicate payment or session.",
          nowIso,
        ),
      ],
    };
    updateDemoState((prev) => ({ ...prev, activeSimulation: nextSim }));
    return nextSim;
  }

  if (targetState === "FAILED") {
    nextSim = {
      ...nextSim,
      events: [
        ...sim.events,
        makeEvent(
          sim.id,
          nextEventSeq,
          "PAYMENT_VERIFICATION",
          "Simulated Payment Cancelled / Failed",
          "Subscriber cancelled or payment failed. No confirmed ledger entry or hotspot session was created; safe retry is available.",
          nowIso,
        ),
      ],
    };
    updateDemoState((prev) => {
      const alreadyCounted = prev.countedFailedSimIds.includes(sim.id);
      return {
        ...prev,
        failedPaymentAttempts: alreadyCounted
          ? prev.failedPaymentAttempts
          : prev.failedPaymentAttempts + 1,
        countedFailedSimIds: alreadyCounted
          ? prev.countedFailedSimIds
          : [...prev.countedFailedSimIds, sim.id],
        activeSimulation: nextSim,
      };
    });
    return nextSim;
  }

  // targetState === "RECONCILIATION_REQUIRED"
  const reconPaymentId = `pay-${sim.id}`;
  const findingId = `find-${sim.id}`;
  const guestName = `Demo Guest ${sim.phoneE164.slice(-4)}`;

  nextSim = {
    ...nextSim,
    events: [
      ...sim.events,
      makeEvent(
        sim.id,
        nextEventSeq,
        "RECONCILIATION",
        "Ambiguous Outcome Routed to Reconciliation",
        `Provider response for ${sim.reference} was inconclusive. Customer is advised not to pay again while an OPEN reconciliation finding is logged.`,
        nowIso,
      ),
    ],
  };

  updateDemoState((prev) => {
    const hasFinding = prev.findings.some((f) => f.id === findingId);
    const hasPayment = prev.payments.some((p) => p.id === reconPaymentId);
    return {
      ...prev,
      payments: hasPayment
        ? prev.payments
        : [
            {
              id: reconPaymentId,
              receipt: sim.reference,
              customerName: guestName,
              phone: sim.phoneE164,
              packageName: sim.packageSnapshot.name,
              amountKes: sim.packageSnapshot.priceKes,
              status: "RECONCILIATION_REQUIRED",
              timeLabel: "Just now (simulated)",
            },
            ...prev.payments,
          ],
      findings: hasFinding
        ? prev.findings
        : [
            {
              id: findingId,
              ruleCode: "PAYMENT_AMBIGUOUS_OUTCOME",
              severity: "HIGH",
              summary: `Ambiguous simulated STK outcome on ${sim.reference} (${sim.packageSnapshot.name}, KES ${sim.packageSnapshot.priceKes}) requires operator verification.`,
              status: "OPEN",
              linkedReference: sim.reference,
            },
            ...prev.findings,
          ],
      activeSimulation: nextSim,
    };
  });
  return nextSim;
}

/** Advance the active synthetic simulation by one deterministic step according to its scenario. */
export function advanceDemoMpesaPayment(): DemoPaymentSimulation {
  const sim = getDemoClientSnapshot().activeSimulation;
  if (!sim) {
    throw new Error("No active synthetic M-Pesa payment simulation to advance.");
  }

  if (sim.state === "PENDING_CONFIRMATION") {
    if (sim.scenario === "FAILED") return transitionDemoMpesaPayment("FAILED");
    if (sim.scenario === "AMBIGUOUS") return transitionDemoMpesaPayment("RECONCILIATION_REQUIRED");
    return transitionDemoMpesaPayment("CONFIRMED");
  }
  if (sim.state === "CONFIRMED") return transitionDemoMpesaPayment("PROVISIONING");
  if (sim.state === "PROVISIONING") return transitionDemoMpesaPayment("ACTIVE");
  if (sim.state === "ACTIVE") {
    if (sim.scenario === "LOST_CLAIM_RESPONSE") {
      return transitionDemoMpesaPayment("CLAIM_RESPONSE_LOST");
    }
    return transitionDemoMpesaPayment("CLAIMED");
  }
  if (sim.state === "CLAIM_RESPONSE_LOST") {
    return transitionDemoMpesaPayment("CLAIM_RECOVERED");
  }
  return sim;
}

/** Idempotent bounded recovery for a lost credential-claim response. */
export function retryDemoClaimCredentials(): {
  simulation: DemoPaymentSimulation;
  credentials: DemoSyntheticCredentials | null;
} {
  const sim = getDemoClientSnapshot().activeSimulation;
  if (!sim) {
    throw new Error("No active synthetic M-Pesa payment simulation to recover.");
  }
  if (sim.state === "CLAIM_RECOVERED") {
    return {
      simulation: sim,
      credentials: getInMemoryDemoCredentials(sim.id),
    };
  }
  const recovered = transitionDemoMpesaPayment("CLAIM_RECOVERED");
  return {
    simulation: recovered,
    credentials: getInMemoryDemoCredentials(recovered.id),
  };
}

/** Clear active simulation so the user can start a fresh safe retry after FAILED (or a new demo run). */
export function clearActiveDemoSimulation(): void {
  updateDemoState((prev) => ({
    ...prev,
    activeSimulation: null,
  }));
}
