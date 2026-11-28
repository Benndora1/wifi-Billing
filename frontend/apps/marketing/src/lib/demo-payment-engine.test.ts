import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  advanceDemoMpesaPayment,
  clearActiveDemoSimulation,
  DEMO_STORAGE_KEY,
  getDemoClientSnapshot,
  getInMemoryDemoCredentials,
  initiateDemoMpesaPayment,
  InvalidDemoPaymentTransitionError,
  InvalidDemoPhoneError,
  normalizeDemoPhone,
  resetDemoState,
  resetDemoStoreForTests,
  retryDemoClaimCredentials,
  transitionDemoMpesaPayment,
} from "@/lib/demo-store";

describe("M12.11.5-A synthetic M-Pesa payment simulation engine", () => {
  const fetchSpy = vi.fn();

  beforeEach(() => {
    window.sessionStorage.clear();
    resetDemoStoreForTests();
    fetchSpy.mockReset();
    globalThis.fetch = fetchSpy;
  });

  it("normalizes valid Kenyan and E.164 phone numbers and rejects malformed inputs", () => {
    expect(normalizeDemoPhone("0712345678")).toBe("+254712345678");
    expect(normalizeDemoPhone("0112 345-678")).toBe("+254112345678");
    expect(normalizeDemoPhone("254712345678")).toBe("+254712345678");
    expect(normalizeDemoPhone("+254712345678")).toBe("+254712345678");
    expect(normalizeDemoPhone("+14155550199")).toBe("+14155550199");

    expect(normalizeDemoPhone("")).toBeNull();
    expect(normalizeDemoPhone("12345")).toBeNull();
    expect(normalizeDemoPhone("abc")).toBeNull();

    expect(() =>
      initiateDemoMpesaPayment({
        packageId: "pkg-24h",
        rawPhone: "invalid-phone",
        scenario: "HAPPY_PATH",
      }),
    ).toThrow(InvalidDemoPhoneError);
  });

  it("executes the full happy path deterministically and updates Steps 1, 2, 5, and 6 consistently", () => {
    const initial = getDemoClientSnapshot();
    const initialSessions = initial.routers[0].activeSessions;
    const initialCustomers = initial.customers.length;
    const initialPayments = initial.payments.length;

    const sim1 = initiateDemoMpesaPayment({
      packageId: "pkg-24h",
      rawPhone: "0712345678",
      scenario: "HAPPY_PATH",
      idempotencyKey: "idem-happy-1",
    });
    expect(sim1.state).toBe("PENDING_CONFIRMATION");
    expect(sim1.phoneE164).toBe("+254712345678");
    expect(sim1.reference).toBe("SIM-WF-1001");

    // Idempotency: re-initiating with the same idempotencyKey returns the exact same simulation
    const replay = initiateDemoMpesaPayment({
      packageId: "pkg-24h",
      rawPhone: "0712345678",
      scenario: "HAPPY_PATH",
      idempotencyKey: "idem-happy-1",
    });
    expect(replay.id).toBe(sim1.id);
    expect(replay.reference).toBe(sim1.reference);

    expect(advanceDemoMpesaPayment().state).toBe("CONFIRMED");
    expect(advanceDemoMpesaPayment().state).toBe("PROVISIONING");
    expect(advanceDemoMpesaPayment().state).toBe("ACTIVE");
    const claimed = advanceDemoMpesaPayment();
    expect(claimed.state).toBe("CLAIMED");

    const updated = getDemoClientSnapshot();
    expect(updated.customers.length).toBe(initialCustomers + 1);
    expect(updated.customers[0].type).toBe("GUEST");
    expect(updated.customers[0].activePackage).toBe("24 Hour Unlimited");
    expect(updated.routers[0].activeSessions).toBe(initialSessions + 1);
    expect(updated.payments.length).toBe(initialPayments + 1);
    expect(updated.payments[0].status).toBe("CONFIRMED");
    expect(updated.payments[0].receipt).toBe("SIM-WF-1001");

    // In-memory credentials exist but are NEVER persisted in sessionStorage
    const creds = getInMemoryDemoCredentials(sim1.id);
    expect(creds).not.toBeNull();
    const storedRaw = window.sessionStorage.getItem(DEMO_STORAGE_KEY) || "";
    expect(storedRaw).not.toContain(creds!.hotspotPassword);
    expect(storedRaw).not.toContain(creds!.hotspotUsername);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("rejects invalid state transitions explicitly", () => {
    initiateDemoMpesaPayment({
      packageId: "pkg-1h",
      rawPhone: "+254712345678",
      scenario: "HAPPY_PATH",
    });

    // Cannot jump directly from PENDING_CONFIRMATION to ACTIVE or CLAIMED
    expect(() => transitionDemoMpesaPayment("ACTIVE")).toThrow(InvalidDemoPaymentTransitionError);
    expect(() => transitionDemoMpesaPayment("CLAIMED")).toThrow(InvalidDemoPaymentTransitionError);

    transitionDemoMpesaPayment("FAILED");
    // Terminal state rejects all further transitions
    expect(() => transitionDemoMpesaPayment("CONFIRMED")).toThrow(
      InvalidDemoPaymentTransitionError,
    );
  });

  it("handles FAILED payments without ledger/session mutations and supports safe retry with new identity", () => {
    const initial = getDemoClientSnapshot();
    const sim1 = initiateDemoMpesaPayment({
      packageId: "pkg-1h",
      rawPhone: "0712345678",
      scenario: "FAILED",
    });
    const failed = advanceDemoMpesaPayment();
    expect(failed.state).toBe("FAILED");

    const afterFail = getDemoClientSnapshot();
    expect(afterFail.payments.length).toBe(initial.payments.length);
    expect(afterFail.customers.length).toBe(initial.customers.length);
    expect(afterFail.routers[0].activeSessions).toBe(initial.routers[0].activeSessions);

    // Safe retry creates a brand-new transaction identity and reference
    clearActiveDemoSimulation();
    const sim2 = initiateDemoMpesaPayment({
      packageId: "pkg-1h",
      rawPhone: "0712345678",
      scenario: "HAPPY_PATH",
    });
    expect(sim2.id).not.toBe(sim1.id);
    expect(sim2.reference).not.toBe(sim1.reference);
  });

  it("handles AMBIGUOUS outcomes by creating exactly one linked OPEN finding and zero confirmed payments or sessions", () => {
    const initial = getDemoClientSnapshot();
    const initialConfirmed = initial.payments.filter((p) => p.status === "CONFIRMED").length;
    const initialFindings = initial.findings.length;
    const initialSessions = initial.routers[0].activeSessions;

    const sim = initiateDemoMpesaPayment({
      packageId: "pkg-24h",
      rawPhone: "0712345678",
      scenario: "AMBIGUOUS",
    });
    const recon = advanceDemoMpesaPayment();
    expect(recon.state).toBe("RECONCILIATION_REQUIRED");

    const after = getDemoClientSnapshot();
    expect(after.payments.filter((p) => p.status === "CONFIRMED").length).toBe(initialConfirmed);
    expect(after.routers[0].activeSessions).toBe(initialSessions);
    expect(after.customers.length).toBe(initial.customers.length);
    expect(after.findings.length).toBe(initialFindings + 1);
    expect(after.findings[0].status).toBe("OPEN");
    expect(after.findings[0].linkedReference).toBe(sim.reference);
  });

  it("recovers exact original in-memory credentials on LOST_CLAIM_RESPONSE without duplicating payment, customer, or session, and resets cleanly", () => {
    const initial = getDemoClientSnapshot();
    const sim = initiateDemoMpesaPayment({
      packageId: "pkg-24h",
      rawPhone: "0712345678",
      scenario: "LOST_CLAIM_RESPONSE",
    });

    expect(advanceDemoMpesaPayment().state).toBe("CONFIRMED");
    expect(advanceDemoMpesaPayment().state).toBe("PROVISIONING");
    expect(advanceDemoMpesaPayment().state).toBe("ACTIVE");
    const originalCreds = getInMemoryDemoCredentials(sim.id);
    expect(originalCreds).not.toBeNull();

    const lost = advanceDemoMpesaPayment();
    expect(lost.state).toBe("CLAIM_RESPONSE_LOST");

    const beforeRetry = getDemoClientSnapshot();
    const recovered1 = retryDemoClaimCredentials();
    expect(recovered1.simulation.state).toBe("CLAIM_RECOVERED");
    expect(recovered1.credentials).toEqual(originalCreds);

    // Idempotent second retry call returns exact same credentials without duplicating anything
    const recovered2 = retryDemoClaimCredentials();
    expect(recovered2.simulation.state).toBe("CLAIM_RECOVERED");
    expect(recovered2.credentials).toEqual(originalCreds);

    const afterRetry = getDemoClientSnapshot();
    expect(afterRetry.payments.length).toBe(beforeRetry.payments.length);
    expect(afterRetry.customers.length).toBe(beforeRetry.customers.length);
    expect(afterRetry.routers[0].activeSessions).toBe(beforeRetry.routers[0].activeSessions);

    // Reset Demo clears all generated records and in-memory credentials
    resetDemoState();
    const afterReset = getDemoClientSnapshot();
    expect(afterReset.activeSimulation).toBeNull();
    expect(afterReset.payments.length).toBe(initial.payments.length);
    expect(afterReset.customers.length).toBe(initial.customers.length);
    expect(afterReset.findings.length).toBe(initial.findings.length);
    expect(afterReset.routers[0].activeSessions).toBe(initial.routers[0].activeSessions);
    expect(getInMemoryDemoCredentials(sim.id)).toBeNull();
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
