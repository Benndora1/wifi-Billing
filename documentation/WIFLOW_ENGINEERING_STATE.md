# WiFlow Engineering State

**Last Updated:** 2026-12-02  
**Active Programme:** **M14 — Complete WiFlow User Interface** (M14.1 Expanded Inventory, Reference UI Gap Analysis, A/B/C Classification & Roadmap complete; ready for M14.2)  
**Paused Programme:** **M13.6 — Pesapal Sandbox Integration and Operational Readiness** (moved into M19 external integrations & production validation while M14 UI completion executes)

---

## 1. Git Lineage & Branch Baseline

| Branch / Milestone | Commit Hash | Status |
|---|---|---|
| `main` | `2e0e7ee104457af78aac86ef4a423c377a5766b9` | Untouched production baseline |
| M12.12-D (`feat/milestone-12-12-analytics-frontend`) | `c1b016ef8d80d03d76679ab802bbd5fd7bec02e2` | Formally Accepted |
| Package-model surgical repair | `61aab35...` | Formally Accepted |
| M13.1 (`feat/milestone-13-1-pesapal-abstraction`) | `e70417b58f6d5df932667e072cde78885fcd5422` | Formally Accepted |
| M13.2 (`feat/milestone-13-2-pesapal-checkout`) | `c991d592f969726ddfea4dcb59e0577cb5044e47` | Formally Accepted |
| M13.3 (`feat/milestone-13-3-pesapal-operations`) | `c83f69e64d3014a2ce5b7f28e279ad43bc9253de` | Formally Accepted |
| M13.4 (`feat/milestone-13-4-pesapal-captive-portal`) | `07adbbb440f99b287fccb5cebb312641f06c96f6` | Formally Accepted |
| M13.5 (`feat/milestone-13-5-pesapal-security-hardening`) | `6f10560e266b899b1ef9e8ebcce7746e6cb21391` | Formally Accepted |
| M14.1 (`feat/milestone-14-1-ui-inventory-roadmap`) | *(Active branch)* | Complete — Inventory, Reference UI Analysis & A/B/C Roadmap |

---

## 2. Subsystem Maturity Snapshot

### Backend (`backend/` — FastAPI + PostgreSQL/RLS + Redis + Celery + FreeRADIUS)
- **Identity, Tenancy & RBAC:** Multi-tenant RLS, HttpOnly cookie + CSRF auth, refresh-token rotation, session management, staff invitations, platform admin onboarding & SaaS plans.
- **Catalog, Vouchers & Subscriptions:** Bandwidth profiles (incl. burst kbps), internet packages (incl. concurrent session limit), immutable package snapshots, hashed voucher batches, subscription lifecycle, transactional outbox, CoA disconnect, RADIUS `radcheck`/`radreply` provisioning.
- **Payments — M-Pesa Daraja:** Gateway encryption (AES-256-GCM), STK Push, callback deduplication, immutable `payments` ledger, allocations, receipts, refunds, reconciliation.
- **Payments — Pesapal API 3.0 (M13.1–M13.5):** Direct-merchant per-ISP abstraction, 5-minute token lifecycle, IPN registration/reuse, hosted checkout, server-controlled return URLs with trusted-origin allowlist, async authoritative `GetTransactionStatus` verification, atomic `FOR UPDATE SKIP LOCKED` leases & stale-job recovery, append-only `PROVIDER_REVERSAL` accounting, deduplicated reconciliation workflows, gateway readiness evaluation (7 states), credential rotation, operational visibility APIs, and fail-closed production approval gate (`pesapal_production_saas_approval_granted=False`).
- **Observability & NOC:** Router fleet polling (CPU, memory, latency, uptime, active sessions), FreeRADIUS NAS sync, reconciliation/recovery sweeps, incident management & acknowledgement, maintenance suppression, alert channels, NOC inbox, BI analytics overview.
- **Database Schema:** Alembic head at `20261202_0021`.
- **Verified Backend Regression Baseline (as of M13.5):** 43/43 core payment, portal, subscription, RADIUS, and full-stack auth tests passing; Ruff and mypy clean.

### Frontend (`frontend/` — Next.js 16 + React 19 + Tailwind CSS v4 + `@wiflow/types`)
- **`captive-portal`:** Complete M-Pesa STK Push, Pesapal hosted checkout (real-Chrome Playwright E2E verified: 4/4 Playwright + 18/18 Vitest), and Voucher redemption flows. Branding, WCAG contrast, a11y, and expanded E2E queued for **M14.7**.
- **`isp-dashboard`:** Core executive overview, customers, packages/vouchers, subscriptions, M-Pesa payments, network fleet, operations, and incidents screens implemented (49 Vitest tests). Light-only theme with fragmented tokens. Full UI completion & reference-inspired operational polish queued in **M14.2–M14.6** (WiFlow dark/light design system, Pesapal UI, visual analytics & NOC/router cards, Packages Cards/Table, actionable Subscriptions, Platform Admin console, live Reports, Settings/Auth polish, RBAC gate alignment).
- **`marketing`:** All 8 pages + interactive guided demo + BI view implemented (25 Vitest tests). Pesapal alignment, `ContactForm` submission target, header Sign-In CTA, legal routes, and accessibility fixes queued for **M14.8**.

---

## 3. Revised Multi-Programme Roadmap (M14–M19)

| Programme | Objective | Status |
|---|---|---|
| **M14** | Complete existing WiFlow UI (Category A + supported B only; WiFlow visual identity) | **Active (M14.1 complete)** |
| **M15** | Communications (SMS & WhatsApp) and Customer Support Ticketing / SLA | Planned |
| **M16** | Postpaid Billing, Recurring Invoicing, Balances & Grace Periods | Planned |
| **M17** | Advanced NOC, 24h Bandwidth Telemetry & Network Inventory (APs, IP Pools, VLANs) | Planned |
| **M18** | CRM (Leads), Installations, Technicians & Customer Devices (CPE) | Planned |
| **M19** | External Integrations & Production Validation (M13.6 Pesapal Sandbox + Hardware Lab) | Planned |

### Active M14 Milestone Sequence
Detailed inventory, reference comparison, design-system audit, and A/B/C classification are maintained in [M14_1_UI_INVENTORY_AND_ROADMAP.md](./M14_1_UI_INVENTORY_AND_ROADMAP.md).

1. **M14.1 (Current):** Frontend inventory, reference UI gap analysis, A/B/C backend classification, design-system audit, and roadmap.
2. **M14.2:** WiFlow design system, dark/light theme, shared SVG chart/progress/view-toggle primitives, RBAC gate alignment, dead-code cleanup.
3. **M14.3:** ISP Payments & Pesapal Operations UI + transaction visibility + `@wiflow/types` contracts.
4. **M14.4:** Executive Dashboard analytics (charts, donut, expiring-soon, recent payments) & NOC Network Overview (MikroTik router cards, Active Alerts strip, Site→Router topology).
5. **M14.5:** Core ISP workflows (Customers RADIUS sync & export, Packages Cards/Table & edit/snapshots, Subscriptions days-left/online-status/pagination/authorized triggers).
6. **M14.6:** Platform Admin console, Operations Worker/Queue views, live Reports, Settings completion, Auth UX polish, and route test coverage.
7. **M14.7:** Captive Portal polish, WCAG contrast/a11y hardening, and expanded Playwright E2E.
8. **M14.8:** Marketing & Guided Demo Pesapal alignment, a11y fixes, and route test coverage.

---

## 4. Open Pre-Production Gates & Tracked Items (Deferred to M19 / Outside M14 UI Scope)

1. **Commercial Gate (Pesapal):** Written confirmation from Pesapal approving the direct-merchant multi-tenant SaaS model with direct settlement to each ISP (`pesapal_production_saas_approval_granted` remains `False`).
2. **M13.6 / M19 Sandbox Validation:** Live Pesapal sandbox validation (auth/token renewal, IPN registration, sandbox checkout, status transitions, callback recovery, real browser DevTools checkout asset inspection for walled-garden rules, and ISP onboarding runbook).
3. **Tracked M13.5 Hardening Item:** Enforce HTTPS port `443` only on approved Pesapal redirect hostnames in backend `validate_pesapal_redirect_url` and frontend `isSafePesapalRedirectUrl`.
4. **Hardware Lab Validation:** Controlled-lab verification on live MikroTik RouterOS v7 + FreeRADIUS hardware (walled-garden leakage test and `link-login-only` POST handoff).
5. **Working-Tree Hygiene:** Keep generated `frontend/apps/captive-portal/next-env.d.ts` and pre-existing unrelated working-tree items out of feature commits.
