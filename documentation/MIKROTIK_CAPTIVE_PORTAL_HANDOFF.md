# MikroTik Hotspot External Captive Portal Handoff Guide

**Milestone:** 8 — Captive Portal & Vouchers  
**Status:** Development baseline — **NOT production-ready until live MikroTik RouterOS v7 browser handoff testing passes**

> **UNVERIFIED ON DEVELOPMENT HOST:** End-to-end browser captive-portal redirect and MikroTik `link-login-only` POST handoff have **not** been tested against live MikroTik RouterOS v7 hardware on this development host. **Do not claim production readiness until every step in Section 3 has passed in a controlled lab.**

---

## 1. RouterOS Walled Garden Requirements

Add the captive-portal hostname and FastAPI public portal hostname to the MikroTik Hotspot Walled Garden so unauthenticated Wi-Fi clients can load the portal and redeem vouchers before authentication completes:

```routeros
/ip hotspot walled-garden
add dst-host=portal.your-domain.example action=allow
add dst-host=api.your-domain.example action=allow
```

---

## 2. Reference MikroTik `hotspot/login.html` Redirect Snippet

Upload this reviewed redirect template to the router's hotspot directory after replacing `<PORTAL_BASE_URL>` and `<TENANT_SLUG>` (WiFiFlow never pushes router configuration automatically):

```html
<!doctype html>
<html>
<head><meta charset="utf-8"><title>Redirecting to Wi-Fi Portal...</title></head>
<body>
  <form name="redirect" action="https://<PORTAL_BASE_URL>/p/<TENANT_SLUG>" method="get">
    <input type="hidden" name="link-login-only" value="$(link-login-only)">
    <input type="hidden" name="mac" value="$(mac)">
    <input type="hidden" name="ip" value="$(ip)">
    <input type="hidden" name="dst" value="$(link-orig)">
    <input type="hidden" name="error" value="$(error)">
    <noscript><button type="submit">Continue to Wi-Fi Login</button></noscript>
  </form>
  <script>document.redirect.submit();</script>
</body>
</html>
```

---

## 3. Mandatory Controlled-Lab Browser Handoff Verification Procedure

Execute and record all checks on a live **MikroTik RouterOS v7** hotspot + **FreeRADIUS 3.2.x** lab with real mobile devices (Android + iOS):

1. **Captive-Network Detection (CNA) Redirect**:
   - Join the lab Wi-Fi SSID on Android and iOS; verify the OS captive-portal assistant opens `https://<PORTAL_BASE_URL>/p/<TENANT_SLUG>` with `link-login-only`, `mac`, `ip`, and `dst` query parameters intact.
2. **Tenant Branding & Package Display**:
   - Confirm the portal loads quickly over the walled garden, displays the tenant's configured `brand_name`, `primary_color`, support contact, and active packages, and exposes zero admin controls or secrets.
3. **Voucher Redemption & Auto-Submit Handoff**:
   - Enter a valid generated voucher code and submit.
   - Verify the portal receives one-time hotspot credentials, validates `link-login-only` is `http://` or `https://`, and auto-submits the hidden POST form (`username`, `password`, `dst`) to the MikroTik gateway.
4. **RADIUS Authentication & Enforcement**:
   - Confirm MikroTik sends `Access-Request` to FreeRADIUS, receives `Access-Accept` with the voucher snapshot's `Mikrotik-Rate-Limit` (`{upload}k/{download}k`) and `Session-Timeout`, and grants internet access.
5. **Error & Fallback Handling**:
   - Test an invalid, revoked, and already-redeemed voucher; verify user-friendly error states and retry without breaking the `link-login-only` parameter.
   - Test with JavaScript auto-submit blocked (or manual click); verify the fallback "Connect to Wi-Fi Now" submit button completes hotspot login.
6. **Open-Redirect Protection**:
   - Load `/p/<TENANT_SLUG>?link-login-only=javascript:alert(1)` and verify the portal rejects the unsafe scheme and does not render a form targeting `javascript:`.
7. **Suspended Tenant Check**:
   - Suspend the tenant via Platform Admin API and verify `/p/<TENANT_SLUG>` renders "Portal Unavailable" (`404` from API).
