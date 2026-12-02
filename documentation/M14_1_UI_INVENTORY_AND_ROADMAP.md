# M14.1 — WiFlow Frontend Inventory, Reference UI Gap Analysis & UI Completion Roadmap

**Milestone:** M14.1 (Programme M14 — Complete WiFlow User Interface)  
**Type:** Read-only inventory, reference UI comparison, A/B/C backend capability classification, design-system audit, and prioritized roadmap (zero application code changes)  
**Baseline Commit:** `6f10560e266b899b1ef9e8ebcce7746e6cb21391` (Accepted M13.5)  
**UI/UX Reference Source:** 11 unique operational screens inspected from `/home/benson/Documents/Wifi/Images` (adopted for information architecture, operational density, analytics presentation, and actionable tables—using **WiFlow's own visual identity**, not the reference product's branding).

---

## 1. Executive Summary

WiFlow's frontend monorepo (`frontend/`) comprises three Next.js 16 (App Router) applications and one shared TypeScript contract package:

| Package / App | Purpose | Routes | Existing Tests | Overall Maturity |
|---|---|---:|---:|---|
| `frontend/apps/isp-dashboard` | ISP Operator & Platform Admin Console | 18 | 49 Vitest | **Substantial — missing Pesapal UI, Platform Admin writes, live Reports, dark/light theme system, visual charts/cards, Settings & Auth polish** |
| `frontend/apps/captive-portal` | Customer Hotspot Captive Portal | 2 | 18 Vitest + 4 Playwright E2E | **High — core M-Pesa, Pesapal, and Voucher flows complete; needs branding/WCAG contrast/a11y/error polish** |
| `frontend/apps/marketing` | Public Marketing Site & Guided Demo | 8 | 25 Vitest | **High visually — zero Pesapal coverage, client-only `ContactForm`, a11y & test gaps** |
| `frontend/packages/types` | Shared `@wiflow/types` Contracts | — | `tsc --noEmit` | **Strong — missing Pesapal ops, Platform Admin write, Worker/Queue, and Staff Invitation types** |

### Core Strategic Findings
1. **35+ Backend Endpoints Already Built, Not Yet Wired in UI:** The backend already implements the entire M13.1–M13.5 Pesapal v3 gateway/operations subsystem, Platform Admin CRUD/recovery/alerts, Worker/Queue observability, Staff Invitations, Session Revoke-All, RADIUS account sync, package snapshots, and subscription outbox/due-sweep triggers.
2. **Visual & Operational Presentation Gap (vs Reference UI):** WiFlow's `isp-dashboard` is currently light-only, table-heavy, and text-dense. Adopting the reference's **dashboard analytics + operational monitoring + actionable data tables** pattern (time-series revenue charts, subscriber distribution donut, expiring-soon widget, router card grid with CPU/memory bars, plan Cards/Table toggle, NOC alerts strip, and actionable subscription rows) can be achieved largely with **existing backend data (Category A)**.
3. **Strict Operational Integrity Safeguard:** Every mutating control in the UI (`Suspend`, `Sync NAS`, `Poll Fleet`, `Acknowledge Incident`, `Revoke Session`, `Reconcile`, `Refund`) must call a verified, permission-gated backend endpoint. No decorative or fake action buttons may be introduced; capabilities lacking backend support are classified **Category B** (missing API contract documented) or **Category C** (deferred to **M15–M19**).

---

## 2. Complete Frontend Inventory & Status Matrix

### 2.1 `frontend/apps/isp-dashboard`

| Route | File (`src/app/...`) | Status | Implemented Capabilities | Concrete Gaps (incl. Reference Comparison) | Tests |
|---|---|---|---|---|---:|
| `/` | `page.tsx` | **PARTIAL** | SSR check against `GET /api/v1/health`, links to `/login` & `/dashboard`. | Still titled `"Milestone 1 — Foundation"`; does not redirect authenticated users or surface `/api/v1/health/dependencies`. | 0 |
| `/login` | `login/page.tsx` | **COMPLETE** | Email/password login (`POST /auth/login`), HttpOnly cookie session, links to `/register` & `/forgot-password`. | No `?next=` return redirect; no link to `/verify-email`. | 0 |
| `/register` | `register/page.tsx` | **PARTIAL** | `full_name`, `email`, `password` (`POST /auth/register`). | Missing optional `phone_e164`; no post-registration link to `/verify-email`. | 0 |
| `/forgot-password` | `forgot-password/page.tsx` | **COMPLETE** | Password reset request (`POST /auth/password-reset/request`). | — | 0 |
| `/reset-password` | `reset-password/page.tsx` | **PARTIAL** | Token + `new_password` (`POST /auth/password-reset/confirm`). | Does not prefill `?token=` from URL; no confirm-password input. | 0 |
| `/verify-email` | `verify-email/page.tsx` | **PARTIAL** | Token verification (`POST /auth/verify-email`). | Does not read `?token=` or auto-verify on load; no inbound link from auth pages. | 0 |
| `/accept-invitation` | `accept-invitation/page.tsx` | **PARTIAL** | Token + optional `full_name` + `password` (`POST /auth/invitations/accept`). | Does not prefill `?token=` from URL. | 0 |
| `/dashboard` | `dashboard/page.tsx`, `AnalyticsKpiCards.tsx` | **PARTIAL** | Executive KPI cards (`ops/*`), distribution bars, unhealthy routers, open reconciliations/incidents, per-site breakdown, BI Overview (`GET /analytics/overview`) with 7-day trend tables. | Trend tables fixed at 7 rows (no interactive Area/Line revenue chart or `7d/30d` window toggle); no Subscriber Status donut chart; no **Expiring Soon** widget; no **Recent Payments** feed; links to placeholder `/dashboard/reports`. | 17 |
| `/dashboard/customers` | `dashboard/customers/page.tsx` | **PARTIAL** | Search/filter/paginate customers, create modal, detail modal with contacts & network accounts. | Missing RADIUS account sync (`POST /radius/accounts/{id}/sync`); no CSV export; no cross-linked active plan/expiry/IP columns; no customer edit/status-toggle API yet (Cat B). | 2 |
| `/dashboard/packages` | `dashboard/packages/page.tsx` | **PARTIAL** | 3 tabs (Packages, Bandwidth Profiles, Vouchers): create/archive/activate; voucher batch generation + printable codes/CSV; inspect/revoke vouchers. | Table-only (no **Cards / Table** toggle showing speed hero, burst speeds, validity, concurrent device limit); no edit modals for existing profiles/packages (`PATCH` exists!); no snapshot inspector (`POST/GET /internet-packages/.../snapshots`); no subscriber count per plan (Cat B). | 1 |
| `/dashboard/subscriptions` | `dashboard/subscriptions/page.tsx` | **PARTIAL** | 4 tabs: Subscriptions (search/filter/suspend), Provisioning Jobs (retry), Disconnect Attempts (CoA), Accounting Anomalies (resolve/dismiss). | Missing color-coded `Days Left`, `Online / Offline` session badge, Router & Framed IP columns; missing manual `Process Outbox` & `Sweep Due` triggers; no pagination; no direct one-click admin renew endpoint (Cat B). | 2 |
| `/dashboard/payments` | `dashboard/payments/page.tsx` | **PARTIAL** | 4 tabs: Ledger (allocations, allocated/ledger refunds), Reconciliations (list + manual create), Gateways (Daraja), Outbox; M-Pesa STK Push modal. | **Entire Pesapal v3 subsystem missing (0/9 endpoints)**: gateway onboarding, IPN sync, readiness/probe, credential rotation, ops summary, verification jobs, reversals, checkout, intent status. Missing `PATCH /payments/reconciliations/{id}` & `POST /payments/intents/{id}/reconcile`. | 2 |
| `/dashboard/network` | `dashboard/network/page.tsx` | **PARTIAL** | 3 tabs (Fleet & Routers, Network Sites, Active Sessions & Usage): fleet KPIs, RADIUS summary, server-filtered/paged routers, bounded fleet poll, register router/site, diagnostics, health check, NAS sync, credential rotation. | Table-only (no **MikroTik Device Card Grid** with CPU/Memory progress bars); no embedded **Active Alerts** strip with one-click Acknowledge; no visual **Site → Router Topology** overview; `GET /routers/{id}` not called for users lacking `ops.read`. | 3 |
| `/dashboard/operations` | `dashboard/operations/page.tsx` | **PARTIAL** | 4 tabs: Reconciliation Findings, Reconciliation Runs, Recovery Operations, Manual Replay Approvals. | Missing Worker & Queue health views (`GET /ops/workers`, `GET /ops/workers/{id}`, `GET /ops/queues`). | 5 |
| `/dashboard/incidents` | `dashboard/incidents/page.tsx` | **COMPLETE** | 4 tabs: Incidents (lifecycle transitions, timeline, comments), Scoped Maintenance Suppression, Alert Channels, Shared NOC Inbox & Delivery Audit. | Tenant-scoped only; platform-level alerts belong in `/dashboard/platform`. | 5 |
| `/dashboard/reports` | `dashboard/reports/page.tsx` | **STUB** | Static hardcoded `CAPABILITY_ROWS` readiness matrix. | **Zero API calls**, zero live charts/tables, zero date-window filters, zero CSV export. | 0 |
| `/dashboard/settings` | `dashboard/settings/page.tsx` | **PARTIAL** | Business branding (`brand_name`, `support_email`, `support_phone_e164`, `primary_color`), Active Sessions + single revoke. | Missing `logo_url`, `portal_welcome_message`, **Revoke All Sessions** (`POST /auth/sessions/revoke-all`), **Staff Invitations** (`POST /auth/invitations`), and Dark/Light theme preference. *(Member list/role edit is Cat B.)* | 0 |
| `/dashboard/platform` | `dashboard/platform/page.tsx` | **PARTIAL** | Read-only tenant list (`GET /platform/tenants`) with client-side filter. | Missing Onboard Tenant, Tenant Status, Tenant Subscription, SaaS Plans CRUD, Platform Recovery, Platform Alerts. **Bug:** `useEffect` fires `GET /platform/tenants` unconditionally for non-platform-admins. | 0 |

#### RBAC Gate Mismatches Identified in `isp-dashboard`
1. **Payments sidebar vs page gate:** `navigation.ts` requires `["payments.read", "payments.manage"]`, while `payments/page.tsx` allows `["payments.read", "payments.manage", "payments.refund", "payments.reconcile"]`.
2. **Network sidebar vs page gate:** `navigation.ts` requires `["network.routers.read", "network.routers.manage", "ops.read"]`, while `network/page.tsx` also allows `network.routers.check` and `network.sites.read` (`network.sites.manage` omitted from both).
3. **Platform page unconditional fetch:** `platform/page.tsx` invokes `GET /api/v1/platform/tenants` inside `useEffect` before checking `auth?.user.is_platform_admin`.

### 2.2 `frontend/apps/captive-portal`
- `/` (`page.tsx`): Static 12-line redirect card using stale `"WiFiFlow"` brand name.
- `/p/[tenantSlug]` (`page.tsx`, `portal-client.tsx`, `HotspotConnectCard.tsx`): Complete M-Pesa STK Push, Pesapal hosted checkout (real-Chrome Playwright verified), and Voucher redemption. **Gaps:** stale `"WiFiFlow"` title in `layout.tsx`; empty-package copy hardcodes `"M-Pesa checkout"`; "Portal Unavailable" lacks retry & 404-vs-5xx distinction; tenant `brandColor` applied with `text-white` without WCAG contrast fallback; `role="tablist"` / `role="radiogroup"` lack `aria-controls` / Arrow-key navigation; no skip-to-content link; Playwright E2E does not cover Voucher redemption or SSR error fallback.

### 2.3 `frontend/apps/marketing`
- 8 routes (`/`, `/product`, `/features`, `/solutions`, `/pricing`, `/demo`, `/demo/workspace`, `/contact`), 25 Vitest tests, zero dead links.
- **Gaps:** zero Pesapal presence across copy, previews, and guided demo; `ContactForm.tsx` is client-only; header lacks Dashboard Sign-In CTA; no `/privacy`, `/terms`, `/security` pages; `CaptivePortalPreview.tsx` looks clickable but is static; 4 `role="tablist"` components lack `aria-controls` / Arrow-key nav; `BiCharts.tsx` tooltip uses `onMouseEnter` only; mobile demo tables lack card views; 5 pages have 0 tests.

### 2.4 `frontend/packages/types` (`@wiflow/types`)
- **Missing contracts:** Pesapal gateway/ops/reconciliation management types, Platform Admin write/recovery/alert types, Worker & Queue types, and Staff Invitation types.

---

## 3. Design System & Reusable Component Audit

### 3.1 WiFlow Visual Identity vs Reference Screenshots
- **Reference Aesthetic:** Dark-mode ERP ("Digital Storm ERP") with emerald-green primary branding, high-density KPI grids, SVG/canvas area & donut charts, metric progress bars, and actionable tables.
- **WiFlow Identity to Preserve:** Deep navy (`#060b16` / `#0b1222` / `#13203b`) and sky-blue (`#0ea5e9` / `#0284c7`) palette already established in `marketing/src/app/globals.css`. Adopt the reference's **layout hierarchy, density, analytics charts, card/table duality, and operational status clarity**—never its branding or green identity.

### 3.2 Design-System Inconsistencies Found
1. **No Dark Mode in `isp-dashboard`:** `isp-dashboard/src/app/globals.css` hardcodes `color-scheme: light` with light-only `@theme` tokens (`--color-surface: #ffffff`, `--color-surface-muted: #f8fafc`). Pages rely heavily on hardcoded `bg-white`, `border-slate-200`, `text-slate-900` classes instead of semantic surface/ink tokens.
2. **Token Fragmentation Across Apps:** `marketing/src/app/globals.css` defines `--color-navy-*` + `--color-brand-*`; `isp-dashboard/src/app/globals.css` omits `--color-navy-*`; `captive-portal/src/app/globals.css` contains only `@import "tailwindcss";`.
3. **Dead Component Code:** `isp-dashboard/src/components/layout/module-placeholder.tsx` (`ModuleScaffold`) has 0 imports.
4. **Missing Reusable UI Primitives in `isp-dashboard/src/components/ui/`:**
   - **Existing (12):** `ConfirmDialog`, `DataTable`, `DistributionBar`, `EmptyState`, `ErrorBanner`, `KpiCard`, `Modal`, `PageHeader`, `PermissionGate`, `SearchFilterBar`, `Skeleton`, `StatusBadge`.
   - **Needed for M14:** `ThemeProvider` + `ThemeToggle` (light/dark semantic tokens), `AreaTrendChart` (accessible keyboard+hover SVG time-series chart), `DonutChart` (status distribution), `MetricProgressBar` (CPU/Memory/Quota utilization bar with threshold colors), `ViewModeToggle` (`Cards / Table` switcher), `GlobalSearchBar` (header quick jump & filter), and `AlertBannerStrip` (inline NOC incident strip with Acknowledge action).

---

## 4. Feature Classification Matrix (Category A / B / C)

Every capability from the reference UI and WiFlow's backlog is classified strictly against the verified backend codebase:
- **Category A:** Already supported by backend APIs; implement UI in **M14** using properly authorized endpoints.
- **Category B:** Partially supported by backend; implement only the supported portion in **M14** and document the exact missing API contract (no fake/decorative controls).
- **Category C:** Requires net-new backend domain modules; **defer to M15–M19**.

### 4.1 ISP Dashboard (`/dashboard`)
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| Executive KPI cards (`Total/Active/Suspended/Expired Subscribers`, `Online Sessions`, `Confirmed Revenue`, `Open Reconciliations`, `Network Availability`) | **A** | `GET /analytics/overview`, `GET /ops/network/summary`, `GET /ops/reconciliation/summary` | M14.4 |
| Revenue Overview interactive Area/Line chart (`7d / 30d` window, gross vs net vs refunds by currency) | **A** | `GET /analytics/overview` (`daily_revenue_trends`, `revenue_by_currency`) | M14.4 |
| Subscriber Status Donut Chart (`Active`, `Suspended`, `Expired`, `Pending`, `Ready`) | **A** | `GET /analytics/overview` (`subscriptions` breakdown) | M14.4 |
| Expiring Soon (Next 14 days) widget with countdown badges | **A** | `GET /subscriptions` (`expires_at`, `status == ACTIVE`) filtered client-side for next 14 days | M14.4 |
| Recent Payments live feed (channel, timestamp, amount, status) | **A** | `GET /payments` (ledger list sorted by `created_at` desc) | M14.4 |
| Global Header Command Search (quick search across loaded/searchable customers, routers, subscriptions) | **B** | Per-module search exists (`GET /customers`, `GET /ops/network/routers`); **missing unified `GET /search?q=`** endpoint (implement client-side quick-nav + routed search in M14; unified search API later) | M14.2 / M17 |
| `Outstanding` receivables KPI card & one-click `Contact` (SMS/WhatsApp) on Expiring Soon | **C** | Requires Postpaid Invoicing (**M16**) and SMS/WhatsApp (**M15**) | M15 / M16 |
| Live 24h Network Bandwidth Area Chart (Gbps Down/Up/Peak) | **C** | Requires time-series interface/SNMP/RADIUS throughput aggregation (**M17**) | M17 |

### 4.2 Network Overview & MikroTik Routers (`/dashboard/network`)
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| NOC KPI cards (`Total Routers`, `Online`, `Offline`, `Degraded`, `Maintenance`, `Active Sessions`, `CoA Ack Rate`, `Open Anomalies`) | **A** | `GET /ops/network/summary`, `GET /ops/network/radius` | M14.4 |
| MikroTik Device **Card Grid + Table** toggle with CPU/Memory progress bars, latency, uptime, active sessions, offline timestamp | **A** | `GET /ops/network/routers` (`latest_cpu_load_pct`, `latest_memory_used_pct`, `latest_latency_ms`, `latest_uptime_seconds`, `active_sessions`, `last_seen_at`) | M14.4 |
| Authorized Router Actions: `Poll Fleet`, `Health Check`, `Sync NAS`, `Rotate Credentials` | **A** | `POST /ops/network/routers/poll`, `POST /routers/{id}/health-check`, `POST /radius/routers/{id}/sync-nas`, `POST /routers/{id}/credentials/rotate` | M14.4 |
| Active Alerts strip with severity, time-ago & one-click `Acknowledge` | **A** | `GET /ops/incidents?status=OPEN`, `POST /ops/incidents/{id}/acknowledge` | M14.4 |
| Read-only **Site → Router Topology** visual hierarchy (click node to inspect router diagnostics) | **A** | `GET /ops/network/summary` (`sites`) + `GET /ops/network/routers` + `GET /ops/network/routers/{id}` | M14.4 |
| Router `Temperature`, `Packet Loss`, `RADIUS Auth/min`, `Auth Success Rate`, `PPPoE vs Hotspot` session split KPIs | **B** | `MonitoredRouterItem` & `RadiusOperationalSummaryResponse` omit temperature, packet loss, auth/min, and session-type split; **missing fields on `RouterMetricPoint` & `RadiusOperationalSummaryResponse`** | M17 |
| Affected customer count per alert & quota-threshold alerts (`84% of quota`) | **B** | `IncidentResponse` lacks `affected_customers_count`; quota-threshold alerting requires automated threshold rule | M17 |
| `Access Points`, `IP Pools`, `VLANs`, and multi-hop L2/L3 Topology (`Core → Distribution → AP → CPE`) | **C** | Net-new network inventory models & polling (**M17**) | M17 |

### 4.3 Customers Directory (`/dashboard/customers`)
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| Customer search, status/type filters, create customer, contacts & network accounts (`HOTSPOT`/`PPPOE`), CSV export | **A** | `GET/POST /customers`, `GET/POST /customers/{id}/contacts`, `GET/POST /customers/{id}/network-accounts` | M14.5 |
| Authorized `Sync RADIUS Account` action in customer detail modal | **A** | `POST /radius/accounts/{account_id}/sync` | M14.5 |
| Customer edit / status toggle (`PATCH /customers/{id}`) & enriched directory columns (current plan, expiry, IP, last login) | **B** | `catalog.py` lacks `PATCH /customers/{id}` and server-side joined summary fields (UI can cross-reference loaded subscriptions/sessions where available, or defer server-side join) | M14.5 / M16 |
| Customer `Balance` column & `Area` / `Leads` / `CPE Devices` links | **C** | Requires Postpaid Ledger (**M16**) and CRM/Field Ops (**M18**) | M16 / M18 |

### 4.4 Internet Packages & Vouchers (`/dashboard/packages`)
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| **Cards / Table** view switcher showing speed hero (`Download / Upload`), `Burst` (`burst_download_kbps`/`burst_upload_kbps`), `Data Limit`, `Validity`, `Concurrent Sessions (Max Devices)`, `Price`, `Renewal Policy` | **A** | `GET /internet-packages`, `GET /bandwidth-profiles` (all fields already exist in schemas!) | M14.5 |
| Edit modals for Bandwidth Profiles & Internet Packages + Package Snapshot inspector/creator | **A** | `PATCH /bandwidth-profiles/{id}`, `PATCH /internet-packages/{id}`, `POST /internet-packages/{id}/snapshots`, `GET /internet-packages/snapshots/{id}` | M14.5 |
| Live **Subscriber Count per Plan** badge on plan cards | **B** | `InternetPackageResponse` lacks `active_subscriber_count`; **missing aggregate count field** (avoid N+1 queries; add aggregate field in backend later or derive cautiously when subscription list is small) | M14.5 / M16 |
| `Install Fee` and `Grace Period` fields on packages | **C** | Requires Postpaid Billing & Recurring Invoicing (**M16**) | M16 |

### 4.5 Subscriptions (`/dashboard/subscriptions`)
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| Actionable Subscriptions table: `Days Left` color-coded badge, `Online / Offline` indicator + Router/IP (cross-referenced from `GET /radius/sessions`), pagination | **A** | `GET /subscriptions` (`expires_at`, `status`, `data_allowance_bytes`, `data_used_bytes`) + `GET /radius/sessions` (`framed_ip_address`, `router_id`, `status`) | M14.5 |
| Authorized actions: `Suspend Subscription`, `Retry Provisioning Job`, `Resolve Anomaly`, `Process Outbox`, `Sweep Due` | **A** | `POST /subscriptions/{id}/suspend`, `POST /subscriptions/provisioning-jobs/{id}/retry`, `POST /subscriptions/accounting/anomalies/{id}/resolve`, `POST /subscriptions/process-outbox`, `POST /subscriptions/sweep-due` | M14.5 |
| One-click `Renew` button & `Payment (Paid/Unpaid)` column on subscriptions | **B** | Renewals currently occur via payment checkout (`POST /payments/stk-push` or `POST /payments/pesapal/checkout`), not a direct `POST /subscriptions/{id}/renew` endpoint. In M14, link to payment initiation rather than faking a renew mutation; add direct postpaid renewal in M16. | M14.5 / M16 |

### 4.6 Payments, Pesapal Operations & Reports (`/dashboard/payments`, `/dashboard/reports`)
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| Full **Pesapal v3 Gateway & Operations UI**: register gateway, sync IPN, readiness/probe, rotate credentials, ops summary, verification jobs, provider reversals, checkout, intent status | **A** | All 9 `POST/GET /payments/pesapal/*` endpoints already exist (M13.1–M13.5) | M14.3 |
| Reconciliation lifecycle workflow (`OPEN → INVESTIGATING → RESOLVED/DISMISSED`) & manual intent reconciliation | **A** | `PATCH /payments/reconciliations/{id}`, `POST /payments/intents/{id}/reconcile` | M14.3 |
| Live **Reports** page replacing static stub: multi-currency revenue charts, activity trends, operational health summary, CSV export | **A** | `GET /analytics/overview`, `GET /ops/network/summary`, `GET /ops/reconciliation/summary`, `GET /payments/pesapal/operations/summary` | M14.6 |
| Formal `Invoices`, `Outstanding` receivables aging, recurring billing runs | **C** | Requires Postpaid Billing (**M16**) | M16 |

### 4.7 Platform Admin, Operations, Settings, Auth & Support
| Feature | Cat | Backend Support / Missing Contract | Target |
|---|:---:|---|---|
| Full **Platform Admin Console** (`/dashboard/platform`): SaaS Plans CRUD, Onboard Tenant, Tenant Status, Tenant Subscription, Platform Recovery, Platform Alerts | **A** | `GET/POST /platform/saas-plans`, `POST /platform/tenants`, `PATCH /platform/tenants/{id}/status`, `PUT /platform/tenants/{id}/subscription`, `/ops/platform/recovery/*`, `/ops/platform/alerts/*` | M14.6 |
| **Worker & Queue Health** tabs in `/dashboard/operations` | **A** | `GET /ops/workers`, `GET /ops/workers/{id}`, `GET /ops/queues` | M14.6 |
| **Settings** completion (`logo_url`, `portal_welcome_message`, `Revoke All Sessions`, `Staff Invitations`) + **Auth UX** (`?next=`, `?token=`, `phone_e164`) | **A** | `PATCH /tenants/me/settings`, `POST /auth/sessions/revoke-all`, `POST /auth/invitations` | M14.6 |
| Tenant Team / Member list & role editor | **B** | `auth.py` supports `POST /auth/invitations`, **missing `GET /tenants/me/members` & `PATCH /tenants/me/members/{id}/role`** | M15 |
| **Support Tickets & SLA Tracking** (UI shell foundation only in M14; no fake ticket mutations) | **C** | No backend ticketing/SLA endpoints exist; establish clean read-only/roadmap UI foundation only if desired, defer full ticketing to **M15** | M15 |
| **SMS & WhatsApp Communications** (automated expiry reminders, receipts, broadcast) | **C** | No backend messaging gateway/templates (**M15**) | M15 |
| **Leads, Installations, Technicians, Customer Devices (CPE)** | **C** | No backend CRM/field-ops modules (**M18**) | M18 |
| **Marketing `ContactForm` submission** | **B** | No public `POST /marketing/contact` endpoint (decide webhook vs `mailto:` vs backend endpoint) | M14.8 |

---

## 5. Revised Multi-Programme Roadmap (M14–M19)

| Programme | Objective |
|---|---|
| **M14** | **Complete Existing WiFlow UI** — Design system & dark/light theme, Pesapal & Payments UI, upgraded Dashboard/NOC/Router Cards, Core ISP Workflows, Platform Admin & Live Reports, Captive Portal & Marketing alignment (Category A + supported B only). |
| **M15** | **Communications & Customer Support** — SMS/WhatsApp automated notifications (expiry reminders, payment receipts) and Customer Support Ticketing with SLA tracking + Tenant Team management API. |
| **M16** | **Postpaid Billing & Recurring Invoicing** — Recurring invoices, customer balances, outstanding receivables, grace periods, installation fees, and direct subscription renewal workflows. |
| **M17** | **Advanced NOC, Telemetry & Network Inventory** — 24h bandwidth time-series graphs, router temperature/packet-loss/RADIUS auth-rate telemetry, Access Points, IP Pools, VLANs, multi-hop topology, and unified global search. |
| **M18** | **CRM, Installations & Field Operations** — Leads pipeline, installation jobs, technician dispatch, and CPE/ONT device inventory. |
| **M19** | **External Integrations & Production Validation** — Live Pesapal sandbox/production validation (M13.6), MikroTik + FreeRADIUS hardware lab verification, and production readiness certification. |

---

## 6. Prioritized M14 Implementation Plan (M14.2–M14.8)

| Milestone | Title | Scope & Deliverables | Backend Deps |
|---|---|---|---|
| **M14.2** | **WiFlow Design System, Dark/Light Theme, Shared Chart Primitives & RBAC Fixes** | Establish semantic CSS tokens (WiFlow navy + sky-blue identity in light & dark modes) in `isp-dashboard`; add `ThemeProvider`/`ThemeToggle`, accessible SVG `AreaTrendChart`, `DonutChart`, `MetricProgressBar`, `ViewModeToggle`, and `AlertBannerStrip`; fix `navigation.ts` RBAC gate mismatches & `platform/page.tsx` unconditional fetch; remove unused `module-placeholder.tsx`; add unit tests. | None |
| **M14.3** | **ISP Payments, Pesapal Operations UI & Transaction Visibility** | Wire all 9 Pesapal endpoints + 2 reconciliation endpoints into `/dashboard/payments` (gateway onboarding, IPN sync, readiness/probe, credential rotation, ops summary, verification jobs, reversals, reconciliation status transitions); add `@wiflow/types` contracts; improve transaction visibility & filtering; add comprehensive Vitest tests. | None (M13.1–M13.5 APIs exist) |
| **M14.4** | **Executive Dashboard Analytics, NOC Overview & MikroTik Router Cards** | Upgrade `/dashboard` (KPI cards, interactive `AreaTrendChart` for Revenue Overview, `DonutChart` for Subscriber Status, `Expiring Soon` 14-day widget, `Recent Payments` feed); upgrade `/dashboard/network` (NOC KPIs, **MikroTik Device Card Grid + Table** toggle with CPU/Memory bars and authorized `Poll Fleet`/`Sync NAS`/`Health Check` actions, **Active Alerts** strip with authorized `Acknowledge`, and read-only Site→Router topology). | None (all Cat A APIs exist) |
| **M14.5** | **Core ISP Workflows (Customers, Packages Cards/Table, Subscriptions Actionable Table)** | `/dashboard/customers`: richer search/filters, CSV export, authorized `Sync RADIUS Account`; `/dashboard/packages`: **Cards / Table** switcher (download/upload/burst/validity/max devices), edit modals (`PATCH`), snapshot inspector; `/dashboard/subscriptions`: `Days Left` badge, `Online/Offline` + Router/IP cross-reference, pagination, authorized `Suspend`/`Process Outbox`/`Sweep Due`, payment-backed renew link; expand Vitest tests. | None (all Cat A APIs exist) |
| **M14.6** | **Platform Admin Console, Operations Observability, Live Reports, Settings & Auth Polish** | Full `/dashboard/platform` writes/recovery/alerts; Worker & Queue Health tabs in `/dashboard/operations`; live `/dashboard/reports` with charts & CSV export; `/dashboard/settings` (`logo_url`, `portal_welcome_message`, Revoke All Sessions, Staff Invitations, theme setting); Auth UX (`?next=`, `?token=`, `phone_e164`); optional read-only Support foundation placeholder marked for M15; Vitest coverage for all 10 currently untested routes. | None (all Cat A APIs exist) |
| **M14.7** | **Captive Portal Polish, Accessibility & Full E2E** | Unify `WiFlow` branding, provider-neutral empty state, retryable 404-vs-5xx error state, WCAG brand-color contrast fallback, WAI-ARIA tabs/radiogroup keyboard nav, skip-to-content link, and Playwright E2E for Voucher redemption & SSR fallback. | None |
| **M14.8** | **Marketing & Interactive Demo Alignment** | Add Pesapal across marketing pages, `CaptivePortalPreview`, `WorkflowShowcase`, and `/demo/workspace`; add Dashboard Sign-In CTA, `focusArea` preselection, and legal/trust routes; fix WAI-ARIA & `BiCharts` keyboard a11y + mobile table cards; resolve `ContactForm` submission target; add missing page tests. | Decision on `ContactForm` target |
