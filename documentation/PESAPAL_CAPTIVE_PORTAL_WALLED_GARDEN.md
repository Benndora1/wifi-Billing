# Pesapal Captive Portal & Walled-Garden Network Design

**Milestone:** M13.4 — Pesapal Captive Portal and Walled-Garden Integration  
**Status:** Development design & operational guide — **NOT production-ready until live MikroTik RouterOS v7 + Pesapal sandbox/production browser inspection passes**

> **UNVERIFIED ON LIVE ROUTER HARDWARE:** No live MikroTik RouterOS v7 router, live FreeRADIUS hotspot, or live Pesapal hosted checkout page was exercised on this development host. Every external asset/issuer host not established from official Pesapal API 3.0 documentation is explicitly labeled as **requiring sandbox/browser inspection** before applying router rules.

---

## 1. End-to-End Captive Portal Payment Network Flow

```text
[Customer Device (Unauthenticated)]
   │  (1) Connects to Wi-Fi SSID; DNS resolves portal host
   │  (2) MikroTik Hotspot redirects to WiFlow Captive Portal (/p/<tenantSlug>)
   ▼
[WiFlow Captive Portal (Next.js) + WiFlow Public API (FastAPI)]  <-- Walled Garden ALLOWED
   │  (3) Customer selects package + Pesapal + enters phone/email
   │  (4) Browser POST /api/v1/portal/<tenantSlug>/payments/pesapal/checkout
   │      (Idempotency-Key; price/currency resolved strictly server-side)
   │  (5) WiFlow Backend calls Pesapal API 3.0 server-to-server (Auth -> SubmitOrderRequest)
   │      *** Backend-to-Pesapal API traffic NEVER traverses the customer's device ***
   │  (6) Backend validates redirect_url and returns redirect_url + opaque status/claim tokens
   ▼
[Pesapal Hosted Checkout Page (HTTPS)]                           <-- Walled Garden ALLOWED (strict host)
   │  (7) Customer completes payment on Pesapal hosted page
   │  (8) Pesapal redirects browser back to WiFlow return URL (/p/<tenantSlug>?pesapal_return=1)
   │  (9) Independently, Pesapal sends IPN to WiFlow backend -> async GetTransactionStatus
   ▼
[WiFlow Captive Portal Return & Bounded Polling]
   │ (10) Browser NEVER trusts return query params; polls WiFlow GET .../status
   │ (11) Backend confirms payment -> transactional outbox -> subscription -> RADIUS radcheck/radreply
   │ (12) Only when portal_status == "ACTIVE" & credentials_ready == true:
   │      Browser claims one-time credentials (POST .../claim-credentials)
   │ (13) Browser POSTs credentials to MikroTik link-login-only -> FreeRADIUS Access-Accept
   ▼
[Customer Device (Authenticated)] --> General internet access governed by RADIUS attributes
```

### Core Security Principle
The walled garden grants **strictly minimal payment connectivity** to load the captive portal and complete hosted checkout—**never general internet access**. Internet access is granted **only** after:
1. Authoritative server-side Pesapal `GetTransactionStatus` confirms `COMPLETED`,
2. WiFlow settles the immutable payment and emits the transactional `payment.confirmed` outbox event,
3. Existing subscription activation and FreeRADIUS provisioning (`ACTIVATE_RADIUS` -> `radcheck`/`radreply`) succeed, and
4. The customer claims credentials and authenticates through MikroTik Hotspot (`link-login-only`) against FreeRADIUS.

---

## 2. Destination Categories & Access Boundaries

| Category | Traffic Path | Required in Customer Walled Garden? | Hosts / Rules | Notes |
|---|---|---|---|---|
| **WiFlow Captive Portal & Public API** | Customer device -> WiFlow | **Yes (Required)** | `portal.<isp-or-wiflow-domain>` and `api.<isp-or-wiflow-domain>` (TCP 443) | Must be exact FQDNs; no wildcards. |
| **Pesapal Hosted Checkout (Sandbox)** | Customer device -> Pesapal | **Yes (Sandbox testing only)** | `cybqa.pesapal.com` (TCP 443) | Validated by WiFlow backend & frontend (`isSafePesapalRedirectUrl`). |
| **Pesapal Hosted Checkout (Production)** | Customer device -> Pesapal | **Yes (Production only, after SaaS approval)** | `pay.pesapal.com` (TCP 443) | Blocked in WiFlow until `pesapal_production_saas_approval_granted=True`. |
| **Pesapal API 3.0 Endpoints** (`/Auth/RequestToken`, `/URLSetup/RegisterIPN`, `/Transactions/SubmitOrderRequest`, `/Transactions/GetTransactionStatus`) | **WiFlow Backend -> Pesapal ONLY** | **NO (Backend-only)** | Server-to-server egress from WiFlow backend | Customer devices NEVER call Pesapal APIs directly. Do not open backend API subnets to unauthenticated Wi-Fi clients. |
| **Pesapal Hosted Checkout Static Assets / Scripts / Fonts** | Customer device -> CDN/Asset hosts | **Requires sandbox/browser inspection** | *Unverified — inspect DevTools Network tab during sandbox checkout* | Do NOT invent CDN domains or whitelist broad cloud provider IP ranges (e.g., entire AWS/Cloudflare/GCP CIDRs). |
| **Card Issuer / 3DS / Mobile-Money Redirect Domains** | Customer device -> Issuer/ACS | **Requires sandbox/browser inspection per enabled payment method** | *Unverified — varies by card network (3DS ACS) and mobile-money method* | Do NOT assume all payment methods share the same domains; M-Pesa STK Push via Pesapal may require zero external issuer browser redirects, whereas 3DS card checkout requires specific ACS/card-network hosts observed during sandbox testing. |
| **DNS Resolution** | Customer device -> Router DNS proxy | **DNS only (UDP/TCP 53 to router)** | RouterOS Hotspot DNS proxy | Distinguish DNS resolution from HTTP/HTTPS forwarding: unauthenticated clients may resolve hostnames via the router's DNS proxy, while Layer-3/4 forwarding remains blocked for all non-walled-garden destinations. |
| **TLS Certificate Validation (OCSP / CRL)** | Customer device -> CA responder | **Optional / Requires sandbox/browser inspection** | *Inspect browser OCSP/CRL requests in lab if strict stapling is absent* | Prefer OCSP stapling on WiFlow hosts; only allow specific CA OCSP responders if mobile OS CNA fails TLS validation without them. |

---

## 3. Network Design Rules (Strict Allowlist Hygiene)

1. **No broad wildcards:** Avoid `*` or overly broad wildcards (such as `*.com`, `*.amazonaws.com`, `*.cloudfront.net`, `*.googleapis.com`). Every host rule must be an exact FQDN unless explicitly justified and documented after browser inspection.
2. **No cloud-provider IP ranges:** Never whitelist entire cloud provider IP blocks or `/8`–`/16` CIDRs in `/ip hotspot walled-garden ip`.
3. **Separate Sandbox vs Production:** Never leave `cybqa.pesapal.com` enabled on a production hotspot after sandbox testing concludes, and never enable `pay.pesapal.com` before Pesapal production approval is granted.
4. **TLS/HTTPS Enforcement:** All captive-portal, WiFlow API, and Pesapal hosted checkout traffic MUST use HTTPS (TCP 443). Do not allow plaintext HTTP (TCP 80) to Pesapal hosts.
5. **No Backend-to-Client Shortcut:** Customer browsers must never receive Pesapal consumer keys, consumer secrets, Bearer tokens, or callback secrets, and must never query Pesapal status endpoints directly.

---

## 4. MikroTik RouterOS v7 Configuration Reference

> **Manual Operator Application Only:** WiFlow never pushes router walled-garden changes automatically. Review and apply these rules manually on a controlled lab router first.

### 4.1 Minimal Baseline Walled Garden (HTTP/HTTPS Host Rules)

```routeros
# 1. WiFlow Captive Portal & Public API (replace with your exact FQDNs)
/ip hotspot walled-garden
add dst-host=portal.your-domain.example dst-port=443 protocol=tcp action=allow comment="wiflow-portal"
add dst-host=api.your-domain.example dst-port=443 protocol=tcp action=allow comment="wiflow-api"

# 2. Pesapal Hosted Checkout (choose ONE environment matching gateway config)
# Sandbox testing ONLY:
add dst-host=cybqa.pesapal.com dst-port=443 protocol=tcp action=allow comment="wiflow-pesapal-sandbox"

# Production ONLY (after Pesapal SaaS/multi-tenant production approval):
# add dst-host=pay.pesapal.com dst-port=443 protocol=tcp action=allow comment="wiflow-pesapal-prod"
```

### 4.2 RouterOS v7 Considerations
- **HTTPS Walled-Garden Matching (`dst-host` vs IP):** In RouterOS v7, `/ip hotspot walled-garden` performs HTTP Host header inspection (HTTP) and TLS SNI / DNS-based dynamic IP population for HTTPS. Ensure the router's DNS resolver (`/ip dns`) is used by Hotspot clients (DHCP option 6 -> router IP) so RouterOS can correlate DNS responses with `dst-host` rules cleanly.
- **Explicit Comment Tagging:** Tag every Pesapal rule with `comment="wiflow-pesapal-sandbox"` or `comment="wiflow-pesapal-prod"` to enable instant auditing and safe rollback.
- **Captive Network Assistant (CNA) Quirks:** iOS/Android CNA mini-browsers may block popups or drop third-party cookies. WiFlow's Pesapal flow uses top-level same-tab redirect (`window.location.assign`) with same-tab `sessionStorage` handoff (zero third-party cookies required).

---

## 5. FreeRADIUS & Hotspot Authorization Interaction

1. **Before Payment Confirmation:** The device is unauthenticated in MikroTik Hotspot. Only `/ip hotspot walled-garden` destinations are reachable. No `radcheck`/`radreply` entry exists yet.
2. **Payment Confirmed (IPN -> Authoritative `GetTransactionStatus`):** WiFlow settles the immutable `payments` row and publishes `payment.confirmed` to `outbox_events`.
3. **Provisioning Worker (`ACTIVATE_RADIUS`):** Existing WiFlow subscription/RADIUS workers create the ephemeral `HOTSPOT` `NetworkAccount` and sync `Cleartext-Password` (`radcheck`) plus `Mikrotik-Rate-Limit` and `Session-Timeout` (`radreply`).
4. **Hotspot Login Handoff:** Only when `GET /api/v1/portal/<tenantSlug>/payments/intents/<id>/status` reports `portal_status="ACTIVE"` and `credentials_ready=true` does the browser claim credentials and POST to MikroTik `link-login-only`.
5. **Authenticated Session:** MikroTik sends RADIUS `Access-Request` to FreeRADIUS, receives `Access-Accept` with `Mikrotik-Rate-Limit` and `Session-Timeout`, and transitions the client out of the walled garden into full rate-limited internet access. Walled-garden rules do **not** bypass FreeRADIUS enforcement once authenticated.

---

## 6. Safe Rollback Procedure

To immediately revoke Pesapal walled-garden access without disrupting the captive portal or M-Pesa/voucher flows:

```routeros
# Remove only Pesapal walled-garden rules by comment tag:
/ip hotspot walled-garden remove [find comment~"^wiflow-pesapal-"]

# Verify remaining rules contain only WiFlow portal & API hosts:
/ip hotspot walled-garden print detail
```

If an ISP also wants to disable Pesapal in the captive portal UI immediately, deactivate the tenant's Pesapal gateway account (or leave `pesapal_production_saas_approval_granted=False` for production); `GET /api/v1/portal/<tenantSlug>/config` immediately returns `pesapal_enabled=false`.

---

## 7. Walled-Garden Leakage & Lab Verification Procedure

Execute all checks on an unauthenticated test client connected to the lab Hotspot SSID **before** completing payment:

1. **Allowed Portal & Hosted Checkout Check:**
   - Verify `https://portal.your-domain.example/p/<tenantSlug>` loads cleanly.
   - Verify `https://cybqa.pesapal.com` (in sandbox lab) completes TLS handshake and renders hosted checkout.
2. **General Internet Blocked Check (Leakage Test):**
   - Attempt HTTPS requests to unrelated external domains (e.g., `https://example.com`, `https://1.1.1.1`, `https://google.com`, `https://youtube.com`).
   - **Expected:** All non-allowlisted destinations are intercepted/redirected to the captive portal or dropped.
3. **Forged Return URL Check:**
   - Manually visit `https://portal.your-domain.example/p/<tenantSlug>?pesapal_return=1&status=COMPLETED&paid=true`.
   - **Expected:** Portal does **not** claim payment success, does **not** issue credentials, and client remains blocked from general internet access.
4. **Pending / Failed Payment Check:**
   - Abandon or fail checkout on Pesapal sandbox and return to WiFlow.
   - **Expected:** Portal shows `PENDING` or `FAILED`; client remains blocked from general internet access.
5. **Provisioning Gate Check:**
   - Confirm payment while pausing the outbox/RADIUS provisioning worker.
   - **Expected:** Portal displays `"Payment Verified"` / `"Activating Wi-Fi"`, does **not** display `"Wi-Fi Ready"`, and client still has **no** general internet access until provisioning completes and MikroTik authenticates via FreeRADIUS.
6. **Sandbox Browser Asset Inspection:**
   - During a real Pesapal sandbox checkout in Chrome/Safari DevTools (Network tab), record every third-party domain requested by the hosted checkout page.
   - Add only the minimum verified HTTPS FQDNs required for checkout rendering/3DS, document each with justification, and re-run Step 2 (Leakage Test).
