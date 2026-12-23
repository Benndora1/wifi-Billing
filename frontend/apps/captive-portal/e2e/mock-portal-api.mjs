import http from "node:http";
import { randomUUID } from "node:crypto";

const PORT = 18081;

const TENANTS = {
  "acme-wifi": {
    tenant_slug: "acme-wifi",
    brand_name: "Acme Hotspot E2E",
    primary_color: "#0284C7",
    logo_url: null,
    portal_welcome_message: "Fast neighborhood Wi-Fi.",
    support_email: "support@acme.test",
    support_phone_e164: "+254700000111",
    currency_code: "KES",
    mpesa_enabled: true,
    pesapal_enabled: true,
    packages: [
      {
        id: "11111111-1111-4111-8111-111111111111",
        code: "HR1",
        name: "1 Hour Express",
        description: "Quick browsing pass",
        package_type: "TIME_BASED",
        price: "50.00",
        currency_code: "KES",
        validity_minutes: 60,
        data_allowance_mb: null,
        is_unlimited: true,
        fair_usage_policy: "Standard FUP",
        concurrent_session_limit: 1,
        download_kbps: 10000,
        upload_kbps: 5000,
      },
      {
        id: "22222222-2222-4222-8222-222222222222",
        code: "DAY1",
        name: "24 Hour Unlimited",
        description: "Full day access",
        package_type: "TIME_BASED",
        price: "150.00",
        currency_code: "KES",
        validity_minutes: 1440,
        data_allowance_mb: null,
        is_unlimited: true,
        fair_usage_policy: "Standard FUP",
        concurrent_session_limit: 2,
        download_kbps: 20000,
        upload_kbps: 10000,
      },
    ],
  },
  "other-isp": {
    tenant_slug: "other-isp",
    brand_name: "Other ISP E2E",
    primary_color: "#0F766E",
    logo_url: null,
    portal_welcome_message: "Other ISP Hotspot.",
    support_email: "help@other.test",
    support_phone_e164: "+254700000999",
    currency_code: "KES",
    mpesa_enabled: true,
    pesapal_enabled: true,
    packages: [
      {
        id: "33333333-3333-4333-8333-333333333333",
        code: "OTHER1",
        name: "Other 1 Hour",
        description: "Other ISP pass",
        package_type: "TIME_BASED",
        price: "75.00",
        currency_code: "KES",
        validity_minutes: 60,
        data_allowance_mb: null,
        is_unlimited: true,
        fair_usage_policy: "Standard FUP",
        concurrent_session_limit: 1,
        download_kbps: 10000,
        upload_kbps: 5000,
      },
    ],
  },
};

let control = {
  forceUntrustedRedirect: false,
  forceNonStandardPortRedirect: false,
  checkoutDelayMs: 0,
  voucherDelayMs: 0,
  statusQueue: ["PENDING"],
};

const intents = new Map();
const checkoutRequests = [];
const voucherRequests = [];
const claimRequests = [];
const mikrotikLogins = [];
const redeemedVouchers = new Set();

function resetState() {
  control = {
    forceUntrustedRedirect: false,
    forceNonStandardPortRedirect: false,
    checkoutDelayMs: 0,
    voucherDelayMs: 0,
    statusQueue: ["PENDING"],
  };
  intents.clear();
  checkoutRequests.length = 0;
  voucherRequests.length = 0;
  claimRequests.length = 0;
  mikrotikLogins.length = 0;
  redeemedVouchers.clear();
}

function readBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
  });
}

function sendJson(res, status, data) {
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers":
      "Content-Type, Idempotency-Key, X-Portal-Status-Token, X-Portal-Claim-Token, X-Claim-Idempotency-Key",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Cache-Control": "no-store, private",
  });
  res.end(JSON.stringify(data));
}

const server = http.createServer(async (req, res) => {
  if (req.method === "OPTIONS") {
    res.writeHead(204, {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Headers":
        "Content-Type, Idempotency-Key, X-Portal-Status-Token, X-Portal-Claim-Token, X-Claim-Idempotency-Key",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    });
    res.end();
    return;
  }

  const url = new URL(req.url || "/", `http://127.0.0.1:${PORT}`);
  const pathname = url.pathname;

  if (pathname === "/_e2e/health") {
    sendJson(res, 200, { ok: true });
    return;
  }

  if (pathname === "/_e2e/reset" && req.method === "POST") {
    resetState();
    sendJson(res, 200, { ok: true });
    return;
  }

  if (pathname === "/_e2e/control" && req.method === "POST") {
    const raw = await readBody(req);
    const patch = JSON.parse(raw || "{}");
    control = { ...control, ...patch };
    sendJson(res, 200, control);
    return;
  }

  if (pathname === "/_e2e/state" && req.method === "GET") {
    sendJson(res, 200, {
      checkoutRequests,
      voucherRequests,
      claimRequests,
      mikrotikLogins,
      intentCount: intents.size,
    });
    return;
  }

  if (pathname === "/mikrotik-login" && req.method === "POST") {
    const raw = await readBody(req);
    const params = new URLSearchParams(raw);
    const entry = {
      username: params.get("username"),
      password: params.get("password"),
      dst: params.get("dst"),
    };
    mikrotikLogins.push(entry);
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    res.end(
      `<!doctype html><html><body><h1>MikroTik Hotspot Connected</h1><p id="mt-user">${entry.username || ""}</p></body></html>`,
    );
    return;
  }

  // GET /api/v1/portal/:slug/config
  const cfgMatch = pathname.match(/^\/api\/v1\/portal\/([^/]+)\/config$/);
  if (cfgMatch && req.method === "GET") {
    const tenant = TENANTS[decodeURIComponent(cfgMatch[1])];
    if (!tenant) {
      sendJson(res, 404, { detail: { code: "TENANT_NOT_FOUND", message: "Not found" } });
      return;
    }
    sendJson(res, 200, tenant);
    return;
  }

  // POST /api/v1/portal/:slug/payments/pesapal/checkout
  const ppMatch = pathname.match(/^\/api\/v1\/portal\/([^/]+)\/payments\/pesapal\/checkout$/);
  if (ppMatch && req.method === "POST") {
    const slug = decodeURIComponent(ppMatch[1]);
    const tenant = TENANTS[slug];
    const raw = await readBody(req);
    const body = JSON.parse(raw || "{}");
    if (control.checkoutDelayMs > 0) {
      await new Promise((r) => setTimeout(r, control.checkoutDelayMs));
    }
    checkoutRequests.push({ slug, provider: "PESAPAL", body, idem: req.headers["idempotency-key"] });

    // Enforce extra=forbid parity: reject caller-supplied callback_url / cancellation_url
    if ("callback_url" in body || "cancellation_url" in body) {
      sendJson(res, 422, { detail: "Extra inputs are not permitted" });
      return;
    }

    const pkg = tenant?.packages.find((p) => p.id === body.internet_package_id);
    if (!tenant || !pkg) {
      sendJson(res, 404, { detail: { code: "PACKAGE_NOT_AVAILABLE", message: "Package not found" } });
      return;
    }

    const intentId = randomUUID();
    const internalRef = `WFPP-E2E-${intentId.slice(0, 8).toUpperCase()}`;
    const statusToken = `st_${randomUUID().replaceAll("-", "")}`;
    const claimToken = `ct_${randomUUID().replaceAll("-", "")}`;
    intents.set(intentId, {
      tenantSlug: slug,
      provider: "PESAPAL",
      packageName: pkg.name,
      expectedAmount: pkg.price,
      currencyCode: pkg.currency_code,
      statusToken,
      claimToken,
      claimed: false,
      pollIdx: 0,
    });

    const redirectUrl = control.forceUntrustedRedirect
      ? "https://evil.attacker.test/phish"
      : control.forceNonStandardPortRedirect
        ? `https://cybqa.pesapal.com:8443/pesapalv3/ui/redirect?OrderTrackingId=trk-${intentId.slice(0, 8)}`
        : `https://cybqa.pesapal.com/pesapalv3/ui/redirect?OrderTrackingId=trk-${intentId.slice(0, 8)}&tenant=${encodeURIComponent(slug)}`;

    sendJson(res, 201, {
      payment_intent_id: intentId,
      internal_reference: internalRef,
      status: "PENDING_CONFIRMATION",
      package_name: pkg.name,
      expected_amount: pkg.price,
      currency_code: pkg.currency_code,
      redirect_url: redirectUrl,
      accepted: true,
      ambiguous: false,
      expires_at: new Date(Date.now() + 30 * 60 * 1000).toISOString(),
      message: "Redirecting you to Pesapal hosted checkout...",
      status_token: statusToken,
      claim_token: claimToken,
    });
    return;
  }

  // POST /api/v1/portal/:slug/payments/stk-push
  const stkMatch = pathname.match(/^\/api\/v1\/portal\/([^/]+)\/payments\/stk-push$/);
  if (stkMatch && req.method === "POST") {
    const slug = decodeURIComponent(stkMatch[1]);
    const tenant = TENANTS[slug];
    const raw = await readBody(req);
    const body = JSON.parse(raw || "{}");
    if (control.checkoutDelayMs > 0) {
      await new Promise((r) => setTimeout(r, control.checkoutDelayMs));
    }
    checkoutRequests.push({ slug, provider: "MPESA", body, idem: req.headers["idempotency-key"] });
    const pkg = tenant?.packages.find((p) => p.id === body.internet_package_id);
    if (!tenant || !pkg) {
      sendJson(res, 404, { detail: { code: "PACKAGE_NOT_AVAILABLE", message: "Package not found" } });
      return;
    }
    const intentId = randomUUID();
    const internalRef = `WF${intentId.slice(0, 8).toUpperCase()}`;
    const statusToken = `st_${randomUUID().replaceAll("-", "")}`;
    const claimToken = `ct_${randomUUID().replaceAll("-", "")}`;
    intents.set(intentId, {
      tenantSlug: slug,
      provider: "MPESA",
      packageName: pkg.name,
      expectedAmount: pkg.price,
      currencyCode: pkg.currency_code,
      statusToken,
      claimToken,
      claimed: false,
      pollIdx: 0,
    });
    sendJson(res, 201, {
      payment_intent_id: intentId,
      internal_reference: internalRef,
      status: "PENDING_CONFIRMATION",
      package_name: pkg.name,
      expected_amount: pkg.price,
      currency_code: pkg.currency_code,
      expires_at: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
      message: "M-Pesa payment prompt sent. Please enter your M-Pesa PIN.",
      status_token: statusToken,
      claim_token: claimToken,
    });
    return;
  }

  // GET /api/v1/portal/:slug/payments/intents/:id/status
  const statusMatch = pathname.match(/^\/api\/v1\/portal\/([^/]+)\/payments\/intents\/([^/]+)\/status$/);
  if (statusMatch && req.method === "GET") {
    const slug = decodeURIComponent(statusMatch[1]);
    const intentId = decodeURIComponent(statusMatch[2]);
    const token = req.headers["x-portal-status-token"];
    const record = intents.get(intentId);
    if (!record || record.tenantSlug !== slug || record.statusToken !== token) {
      sendJson(res, 401, {
        detail: { code: "PORTAL_STATUS_TOKEN_INVALID", message: "Invalid status token." },
      });
      return;
    }

    const q = control.statusQueue.length ? control.statusQueue : ["PENDING"];
    const statusVal = q[Math.min(record.pollIdx, q.length - 1)];
    record.pollIdx += 1;

    const msgMap = {
      PENDING:
        record.provider === "PESAPAL"
          ? "Waiting for authoritative Pesapal payment verification."
          : "Waiting for M-Pesa payment confirmation.",
      CONFIRMED: "Payment verified. Preparing your Wi-Fi access...",
      PROVISIONING: "Provisioning your Wi-Fi session...",
      ACTIVE: "Wi-Fi access is ready. Claim credentials to connect.",
      FAILED: "Payment failed or expired.",
      RECONCILIATION_REQUIRED: "Payment requires operator verification.",
    };

    sendJson(res, 200, {
      payment_intent_id: intentId,
      portal_status: statusVal,
      package_name: record.packageName,
      expected_amount: record.expectedAmount,
      currency_code: record.currencyCode,
      rate_limit: statusVal === "ACTIVE" ? "10M/20M" : null,
      session_timeout_seconds: statusVal === "ACTIVE" ? 86400 : null,
      expires_at: statusVal === "ACTIVE" ? new Date(Date.now() + 86400 * 1000).toISOString() : null,
      credentials_ready: statusVal === "ACTIVE" && !record.claimed,
      credentials_claimed: record.claimed,
      status_token_expires_at: new Date(Date.now() + 30 * 60 * 1000).toISOString(),
      message: msgMap[statusVal] || "Checking status...",
    });
    return;
  }

  // POST /api/v1/portal/:slug/vouchers/redeem
  const voucherMatch = pathname.match(/^\/api\/v1\/portal\/([^/]+)\/vouchers\/redeem$/);
  if (voucherMatch && req.method === "POST") {
    const slug = decodeURIComponent(voucherMatch[1]);
    const raw = await readBody(req);
    const body = JSON.parse(raw || "{}");
    if (control.voucherDelayMs > 0) {
      await new Promise((r) => setTimeout(r, control.voucherDelayMs));
    }
    const normalizedCode = String(body.code || "").trim().toUpperCase();
    voucherRequests.push({ slug, code: normalizedCode, body });

    if (normalizedCode !== "WF-VALID-100") {
      sendJson(res, 404, {
        detail: { code: "VOUCHER_NOT_FOUND", message: "Invalid or expired voucher code." },
      });
      return;
    }

    const voucherKey = `${slug}:${normalizedCode}`;
    if (redeemedVouchers.has(voucherKey)) {
      sendJson(res, 409, {
        detail: {
          code: "VOUCHER_ALREADY_REDEEMED",
          message: "This voucher has already been redeemed.",
        },
      });
      return;
    }

    redeemedVouchers.add(voucherKey);
    sendJson(res, 200, {
      hotspot_username: `vch_${slug}_100`,
      hotspot_password: `vpw_${slug}_100`,
      package_name: "1 Hour Express",
      rate_limit: "5M/10M",
      session_timeout_seconds: 3600,
      expires_at: new Date(Date.now() + 3600 * 1000).toISOString(),
      message: "Voucher verified. Completing Wi-Fi hotspot login...",
    });
    return;
  }

  // POST /api/v1/portal/:slug/payments/intents/:id/claim-credentials
  const claimMatch = pathname.match(
    /^\/api\/v1\/portal\/([^/]+)\/payments\/intents\/([^/]+)\/claim-credentials$/,
  );
  if (claimMatch && req.method === "POST") {
    const slug = decodeURIComponent(claimMatch[1]);
    const intentId = decodeURIComponent(claimMatch[2]);
    const token = req.headers["x-portal-claim-token"];
    claimRequests.push({ slug, intentId });
    const record = intents.get(intentId);
    if (!record || record.tenantSlug !== slug || record.claimToken !== token) {
      sendJson(res, 401, {
        detail: { code: "PORTAL_CLAIM_TOKEN_INVALID", message: "Invalid claim token." },
      });
      return;
    }
    record.claimed = true;
    sendJson(res, 200, {
      hotspot_username: `hs_${slug}_${intentId.slice(0, 6)}`,
      hotspot_password: `pw_${intentId.slice(0, 8)}`,
      package_name: record.packageName,
      rate_limit: "10M/20M",
      session_timeout_seconds: 86400,
      expires_at: new Date(Date.now() + 86400 * 1000).toISOString(),
      message: "Completing Wi-Fi hotspot login...",
    });
    return;
  }

  sendJson(res, 404, { detail: "Not found" });
});

server.listen(PORT, "127.0.0.1", () => {
  console.log(`Mock Portal API listening on http://127.0.0.1:${PORT}`);
});
