# WiFlow Engineering State

**Last Updated:** 2026-12-02  
**Completed Programme:** **M14 — Complete WiFlow User Interface** (M14.1–M14.7 formally accepted; M14.8 ready for final review)  
**Next Programme:** **Dedicated External Integration & Production Validation Programme (M19 / M13.6)** — Live Pesapal API 3.0 sandbox, M-Pesa Daraja, FreeRADIUS, and MikroTik RouterOS hardware validation.

---

## 1. Git Lineage & Branch Baseline

| Branch / Milestone | Commit Hash | Status |
|---|---|---|
| `main` | `2e0e7ee104457af78aac86ef4a423c377a5766b9` | Untouched production baseline |
| M12.12-D (`feat/milestone-12-12-analytics-frontend`) | `c1b016ef8d80d03d76679ab802bbd5fd7bec02e2` | Formally Accepted |
| M13.1 (`feat/milestone-13-1-pesapal-abstraction`) | `e70417b58f6d5df932667e072cde78885fcd5422` | Formally Accepted |
| M13.2 (`feat/milestone-13-2-pesapal-checkout-verification`) | `c991d592f969726ddfea4dcb59e0577cb5044e47` | Formally Accepted |
| M13.3 (`feat/milestone-13-3-pesapal-operations`) | `c83f69e64d3014a2ce5b7f28e279ad43bc9253de` | Formally Accepted |
| M13.4 (`feat/milestone-13-4-pesapal-captive-portal`) | `07adbbb440f99b287fccb5cebb312641f06c96f6` | Formally Accepted |
| M13.5 (`feat/milestone-13-5-pesapal-security-hardening`) | `6f10560e266b899b1ef9e8ebcce7746e6cb21391` | Formally Accepted |
| M14.1 (`feat/milestone-14-1-ui-inventory-roadmap`) | `5f7319038a2c7b7bd4d75c3be6e3c7d40c470384` | Formally Accepted |
| M14.2 (`feat/milestone-14-2-design-system`) | `a0350364bea9309ca516d70752c05c9dd1e3ef58` | Formally Accepted |
| M14.3 (`feat/milestone-14-3-payments-pesapal-ui`) | `e47ea1c695e24c28c204919f57a153385190f444` | Formally Accepted |
| M14.4 (`feat/milestone-14-4-dashboard-noc-ui`) | `aa8564a89f3d499da8ce8bec722cff9f7240ecb0` | Formally Accepted |
| M14.5 (`feat/milestone-14-5-customers-packages-subscriptions`) | `fd5219d0d252c827221477c6b2db13468e37e246` | Formally Accepted |
| M14.6 (`feat/milestone-14-6-platform-ops-settings-ui`) | `baca7067571c0f29cd1ac77193cc97a5cca831c6` | Formally Accepted |
| M14.7 (`feat/milestone-14-7-portal-accessibility-e2e`) | `af8192b8820f42458598ce1f0eaa109d4cd499d9` | Formally Accepted |
| M14.8 (`feat/milestone-14-8-marketing-interactive-demo`) | `3a4e4329f2632ba5c9c5f4826eda2cb83a308580` | Formally Accepted |
| M14.9 (`feat/milestone-14-9-captive-portal-ux`) | *(Active branch)* | Complete — Compact Sticky ISP Header, 2-Col Mobile Package Grid & UX Polish |

---

## 2. Completed M14 UI Scope

### `@wiflow/isp-dashboard` (20 routes, 80/80 Vitest)
- **Design System (M14.2):** Semantic dark/light/system tokens, `ThemeProvider`/`ThemeToggle`, zero-dependency SVG `AreaTrendChart`, `DonutChart`, `MetricProgressBar`, `ViewModeToggle`, `AlertBannerStrip`, RBAC alignment, reduced-motion support.
- **Payments & Pesapal Operations (M14.3):** Transaction KPIs, history/filtering, lifecycle detail views, Pesapal gateway onboarding/readiness, write-only credential rotation, reconciliation review, and provider reversals visibility.
- **Executive Dashboard & NOC Overview (M14.4):** Revenue trends with strict per-currency separation, subscriber status breakdown, expiring-soon widget, recent payments feed, NOC KPIs, incident acknowledgement, site-to-router topology, and MikroTik router cards/table with pagination.
- **Core ISP Workflows (M14.5):** Customer directory & FreeRADIUS sync, Package Cards/Table views with edit & immutable snapshot inspector, Subscription validity/online-session visibility & confirmed operational triggers (`Process Outbox`, `Sweep Due`).
- **Platform Admin, Operations, Reports, Settings & Auth (M14.6):** 3-tab Platform Admin console (`ISP Tenants`, `SaaS Plans`, `Background Workers`), tenant `Queue Health` tab, live currency-separated Reports with RFC-4180 formula-safe CSV exports, Settings branding (`logo_url`, `portal_welcome_message`), `members.invite`-gated Staff Invitations, confirmed `Revoke All Sessions`, open-redirect-safe auth flows, and dark/light semantic modal styling (M14.7).

### `@wiflow/captive-portal` (3 routes, 22/22 Vitest + 9/9 Real-Chrome Playwright E2E)
- **Subscriber Journeys (M13.4–M13.5, M14.7, M14.9):** Compact sticky ISP header with Call (`tel:`) and WhatsApp (`wa.me`) support links (only when configured) and optional device MAC badge, responsive 2-column mobile / 3-column desktop price-first package grid with actual backend specs (`↓ Download / ↑ Upload`, validity, data/FUP, device limits), scroll-to-top navigation, safe logo fallback, M-Pesa STK Push, Pesapal API 3.0 hosted checkout, Voucher redemption, authoritative server-side status polling, one-time credential claiming, HTTPS port-443 Pesapal allowlist enforcement, strict local/allowlisted MikroTik handoff validation, reduced-motion, visible focus rings, and 44px touch targets.

### `@wiflow/marketing` (11 routes, 29/29 Vitest + 2/2 Real-Chrome Playwright E2E)
- **Public Website & Trust Pages (M14.8):** Responsive marketing site (`/`, `/product`, `/features`, `/solutions`, `/pricing`, `/demo`, `/demo/workspace`, `/contact`, `/security`, `/privacy`, `/terms`) aligned with M-Pesa Daraja and Pesapal API 3.0 capabilities, Open Graph metadata, WAI-ARIA keyboard tablist navigation, reduced-motion support, and interactive captive portal preview.
- **Interactive Demo (`/demo/workspace`):** 100% client-side deterministic sandbox with clearly labelled synthetic data, 6 guided ISP operational workflows, Business Intelligence view, one-click `Reset Demo`, and verified zero live API or payment-provider requests.

---

## 3. Deferred Backend-Dependent Items (Not Fabricated in M14)
- Customer profile PATCH editing, tenant staff member directory/role editor, and MFA configuration.
- Custom date-range SQL reports and automated scheduled email/PDF report delivery.
- Communications (SMS/WhatsApp) & Customer Support Ticketing / SLA (M15).
- Postpaid recurring invoicing, balances & grace periods (M16).
- 24h bandwidth telemetry & extended network inventory (M17).
- CRM leads, field installations, technicians & CPE tracking (M18).
- Server-side marketing enquiry CRM/webhook endpoint (`ContactForm` validates locally with copyable summary).

---

## 4. Post-M14 Integration Programme Priorities (M19 / M13.6)
1. **Commercial Gate (Pesapal):** Written confirmation from Pesapal approving the direct-merchant multi-tenant SaaS model (`pesapal_production_saas_approval_granted` remains `False`).
2. **Live Sandbox Validation (M13.6):** End-to-end validation against live Pesapal API 3.0 sandbox & Safaricom Daraja sandbox (OAuth token renewal, IPN registration, hosted checkout, 3DS/CDN walled-garden inspection, callback verification, reconciliation).
3. **Hardware Lab Validation:** Live MikroTik RouterOS v7 + FreeRADIUS lab testing (`radcheck`/`radreply` provisioning, CoA disconnect, walled-garden leakage test, and `link-login-only` POST handoff).
4. **Backend Port-443 Parity:** Enforce HTTPS port `443` only on approved Pesapal redirect hostnames in backend `validate_pesapal_redirect_url` (frontend `isSafePesapalRedirectUrl` completed in M14.7).
5. **Working-Tree Hygiene:** Keep pre-existing unrelated working-tree items out of feature commits.
