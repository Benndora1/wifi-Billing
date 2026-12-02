# M14.1 — WiFlow Frontend Inventory, Gap Analysis & UI Completion Roadmap

**Milestone:** M14.1 (Programme M14 — Complete WiFlow User Interface)  
**Type:** Read-only inventory, gap analysis, and prioritized roadmap (zero UI/backend code changes)  
**Baseline Commit:** `6f10560e266b899b1ef9e8ebcce7746e6cb21391` (Accepted M13.5)

---

## 1. Executive Summary

WiFlow's frontend monorepo (`frontend/`) comprises three Next.js 16 (App Router) applications and one shared TypeScript contract package:

| Package / App | Purpose | Routes | Existing Tests | Overall Maturity |
|---|---|---:|---:|---|
| `frontend/apps/isp-dashboard` | ISP Operator & Platform Admin Console | 18 | 49 Vitest | **Substantial — key gaps in Pesapal UI, Platform Admin writes, Reports, Settings, and Auth UX** |
| `frontend/apps/captive-portal` | Customer Hotspot Captive Portal | 2 | 18 Vitest + 4 Playwright E2E | **High — core M-Pesa, Pesapal, and Voucher flows complete; needs branding/a11y/error polish** |
| `frontend/apps/marketing` | Public Marketing Site & Guided Demo | 8 | 25 Vitest | **High visually — completely missing Pesapal coverage, client-only ContactForm, a11y polish** |
| `frontend/packages/types` | Shared `@wiflow/types` Contracts | — | `tsc --noEmit` | **Strong — missing Pesapal gateway/ops/reconciliation management types** |

**Key Finding:** The backend has already implemented 35+ tenant and platform endpoints (notably the entire M13.1–M13.5 Pesapal gateway/operations subsystem, Platform Admin CRUD/recovery/alerting, Worker/Queue observability, Staff Invitations, and Session Revoke-All) that are **not yet wired into `isp-dashboard`**. Meanwhile, `/dashboard/reports` remains a static placeholder table, and `marketing` has zero mention of Pesapal.

---

## 2. Complete Frontend Inventory & Status Matrix

### 2.1 `frontend/apps/isp-dashboard`

#### Layout, Navigation & Shared UI Components
- **Shell & Context:** `src/components/layout/dashboard-shell.tsx` (responsive sidebar, tenant switcher, NOC unread inbox polling), `src/context/auth-context.tsx` (HttpOnly cookie session + CSRF + RBAC helpers), `src/lib/navigation.ts`, `src/lib/api-client.ts`, `src/lib/focus-trap.ts`.
- **Reusable UI Library (`src/components/ui/`):** `confirm-dialog.tsx`, `data-table.tsx`, `distribution-bar.tsx`, `empty-state.tsx`, `error-banner.tsx`, `kpi-card.tsx`, `modal.tsx`, `page-header.tsx`, `permission-gate.tsx`, `search-filter-bar.tsx`, `skeleton.tsx`, `status-badge.tsx`.
- **Unused Scaffold:** `src/components/layout/module-placeholder.tsx` (`ModuleScaffold`) — **0 imports across the codebase** (dead code to remove during M14.4).

#### Page-by-Page Inventory

| Route | File (`src/app/...`) | Status | Implemented Capabilities | Concrete Gaps | Tests |
|---|---|---|---|---|---:|
| `/` | `page.tsx` | **PARTIAL** | SSR live check against `GET /api/v1/health`, links to `/login` & `/dashboard`. | Still titled `"Milestone 1 — Foundation"` health check; does not surface `/api/v1/health/dependencies` or redirect signed-in users. | 0 |
| `/login` | `login/page.tsx` | **COMPLETE** | Email/password login (`POST /auth/login`), cookie session, error banner, links to `/register` & `/forgot-password`. | No `?next=` return redirect; no link to `/verify-email`. | 0 |
| `/register` | `register/page.tsx` | **PARTIAL** | `full_name`, `email`, `password` registration (`POST /auth/register`). | Missing optional `phone_e164` field; no post-registration link to `/verify-email`. | 0 |
| `/forgot-password` | `forgot-password/page.tsx` | **COMPLETE** | Password reset request (`POST /auth/password-reset/request`). | — | 0 |
| `/reset-password` | `reset-password/page.tsx` | **PARTIAL** | Token + `new_password` confirm (`POST /auth/password-reset/confirm`). | Does not read `?token=` from URL (manual paste only); no confirm-password input. | 0 |
| `/verify-email` | `verify-email/page.tsx` | **PARTIAL** | Token verification (`POST /auth/verify-email`). | Does not read `?token=` from URL or auto-verify on load; no inbound link from auth pages. | 0 |
| `/accept-invitation` | `accept-invitation/page.tsx` | **PARTIAL** | Token + optional `full_name` + `password` (`POST /auth/invitations/accept`). | Does not read `?token=` from URL (manual paste only). | 0 |
| `/dashboard` | `dashboard/page.tsx`, `AnalyticsKpiCards.tsx` | **COMPLETE** | Executive KPI cards (`ops/*` summaries), distribution bars, unhealthy routers, open reconciliations/incidents, per-site breakdown, BI Overview (`GET /analytics/overview`) with per-currency revenue KPIs & 7-day trend tables, tenant-switch race guards. | Trend tables fixed at 7 rows (no 30-day toggle or chart view); links to placeholder `/dashboard/reports`. | 17 |
| `/dashboard/customers` | `dashboard/customers/page.tsx` | **PARTIAL** | Search/filter/paginate customers, create customer modal, detail modal with contacts & network accounts. | Missing RADIUS account sync button (`POST /radius/accounts/{account_id}/sync`). *(Backend `catalog.py` has no customer edit/delete endpoint yet.)* | 2 |
| `/dashboard/packages` | `dashboard/packages/page.tsx` | **PARTIAL** | 3 tabs (Packages, Bandwidth Profiles, Vouchers): create/archive/activate profiles & packages; generate voucher batches with one-time printable codes + CSV/copy; inspect/revoke vouchers. | No edit modal for existing profiles or packages (only status toggle); no package snapshot view/creation (`POST/GET /internet-packages/.../snapshots`). | 1 |
| `/dashboard/subscriptions` | `dashboard/subscriptions/page.tsx` | **PARTIAL** | 4 tabs: Subscriptions (search/filter/suspend), Provisioning Jobs (retry), Disconnect Attempts (CoA), Accounting Anomalies (resolve/dismiss). | Missing manual operational triggers (`POST /subscriptions/process-outbox`, `POST /subscriptions/sweep-due`); no pagination on large lists. | 2 |
| `/dashboard/payments` | `dashboard/payments/page.tsx` | **PARTIAL** | 4 tabs: Ledger (allocations, allocated/ledger refunds), Reconciliations (list + manual create), Gateways (list + Daraja registration), Outbox; M-Pesa STK Push modal with `Idempotency-Key`. | **Entire Pesapal v3 subsystem missing (0/9 endpoints)**: gateway registration, IPN sync, readiness/probe, credential rotation, ops summary, verification jobs, reversals, checkout, intent status. Also missing `PATCH /payments/reconciliations/{id}` workflow and `POST /payments/intents/{id}/reconcile`. | 2 |
| `/dashboard/network` | `dashboard/network/page.tsx` | **COMPLETE** | 3 tabs (Fleet & Routers, Network Sites, Active Sessions & Usage): fleet KPIs, RADIUS summary, server-filtered/paged routers, bounded fleet poll, register router/site, diagnostics, health check, FreeRADIUS NAS sync, credential rotation. | Minor: `GET /routers/{id}` not called for `network.routers.read` users lacking `ops.read`. | 3 |
| `/dashboard/operations` | `dashboard/operations/page.tsx` | **PARTIAL** | 4 tabs: Reconciliation Findings (server-filtered/paged + review), Reconciliation Runs, Recovery Operations (events, cancel, bounded sweep), Manual Replay Approvals (stuck jobs, dead-letter replay). | Missing Worker & Queue health views (`GET /ops/workers`, `GET /ops/workers/{id}`, `GET /ops/queues`). | 5 |
| `/dashboard/incidents` | `dashboard/incidents/page.tsx` | **COMPLETE** | 4 tabs: Incidents (lifecycle transitions, timeline, comments), Scoped Maintenance Suppression, Alert Channels (write-only secrets), Shared NOC Inbox & Delivery Audit. | Tenant-scoped only; platform-level alert channels/inbox belong in `/dashboard/platform`. | 5 |
| `/dashboard/reports` | `dashboard/reports/page.tsx` | **PLACEHOLDER / STUB** | Static hardcoded `CAPABILITY_ROWS` readiness matrix. | **Zero API calls**, zero live charts/tables, zero date-range filters, zero CSV export. | 0 |
| `/dashboard/settings` | `dashboard/settings/page.tsx` | **PARTIAL** | Business branding form (`brand_name`, `support_email`, `support_phone_e164`, `primary_color`) and Active Sessions list + single-session revoke. | Missing `logo_url` and `portal_welcome_message` fields; missing **Revoke All Sessions** (`POST /auth/sessions/revoke-all`); missing **Staff Invitations** (`POST /auth/invitations`). *(Backend has no member list/role edit API yet.)* | 0 |
| `/dashboard/platform` | `dashboard/platform/page.tsx` | **PARTIAL** | Lists platform tenants (`GET /platform/tenants`) with client-side search & status filter. | **Read-only stub**: missing Onboard Tenant (`POST /platform/tenants`), Tenant Status (`PATCH`), Tenant Subscription (`PUT`), SaaS Plans (`GET/POST /platform/saas-plans`), Platform Recovery (`/ops/platform/recovery/*`), and Platform Alerts (`/ops/platform/alerts/*`). **Bug:** `useEffect` fires `GET /platform/tenants` unconditionally even for non-platform-admins. | 0 |

#### RBAC Gate Mismatches Identified in `isp-dashboard`
1. **Payments sidebar vs page gate:** `navigation.ts` requires `["payments.read", "payments.manage"]`, while `payments/page.tsx` allows `["payments.read", "payments.manage", "payments.refund", "payments.reconcile"]`. Users with only `payments.refund` or `payments.reconcile` cannot see Payments in the sidebar.
2. **Network sidebar vs page gate:** `navigation.ts` requires `["network.routers.read", "network.routers.manage", "ops.read"]`, while `network/page.tsx` also allows `network.routers.check` and `network.sites.read` (and `network.sites.manage` is omitted from both).
3. **Platform page unconditional fetch:** `platform/page.tsx` invokes `GET /api/v1/platform/tenants` inside `useEffect` before checking `auth?.user.is_platform_admin`.

---

### 2.2 `frontend/apps/captive-portal`

| Route / Component | Status | Implemented Capabilities | Concrete Gaps | Tests |
|---|---|---|---|---:|
| `/` (`src/app/page.tsx`) | **PARTIAL** | Static 12-line card instructing hotspot redirect. | Uses stale `"WiFiFlow"` brand name (vs `"WiFlow"`); no troubleshooting/support guidance. | 0 |
| `/p/[tenantSlug]` (`page.tsx`, `portal-client.tsx`, `HotspotConnectCard.tsx`) | **COMPLETE (needs polish)** | SSR tenant config load, M-Pesa STK Push, Pesapal hosted checkout (server-controlled return URLs + same-tab `sessionStorage` handoff + forged-param rejection), Voucher redemption, bounded polling, atomic credential claim, MikroTik `link-login-only` POST handoff. | 1. Stale `"WiFiFlow"` in `layout.tsx` title.<br>2. Empty package copy hardcodes `"M-Pesa checkout"` (`portal-client.tsx:1538`).<br>3. "Portal Unavailable" page has no retry action and does not distinguish 404 vs 5xx.<br>4. Tenant `brandColor` applied directly with `text-white` without WCAG contrast safeguard.<br>5. `role="tablist"` / `role="radiogroup"` missing `aria-controls` and Arrow-key roving focus; no skip-to-content link.<br>6. Playwright E2E covers Pesapal + M-Pesa regression, not Voucher redemption or SSR error page. | 18 Vitest + 4 Playwright |

---

### 2.3 `frontend/apps/marketing`

| Route / Area | Status | Implemented Capabilities | Concrete Gaps | Tests |
|---|---|---|---|---:|
| `/` (Home), `/product`, `/features`, `/solutions`, `/pricing`, `/demo`, `/demo/workspace`, `/contact` | **COMPLETE (product-alignment & a11y gaps)** | All 8 routes implemented with zero dead links (`href="#"` absent); full interactive 6-step guided demo + Business Intelligence view + M-Pesa STK simulator. | 1. **Zero Pesapal presence** (`0` matches across `marketing/src`); all copy, previews, and demo simulator portray M-Pesa + Vouchers as the only payment methods.<br>2. **`ContactForm.tsx` is client-only** (no backend endpoint, webhook, or `mailto:` submission).<br>3. **Header lacks Dashboard Sign-In CTA** (`NEXT_PUBLIC_DASHBOARD_URL` only referenced in `/demo`).<br>4. **No legal/trust pages** (`/privacy`, `/terms`, `/security`); footer "Request a Demo" & "Contact Sales" link identically without preselecting `focusArea`.<br>5. `CaptivePortalPreview.tsx` package cards & pay button look clickable but are static divs.<br>6. **Accessibility:** `role="tablist"` across 4 components missing `aria-controls` / Arrow-key navigation; `RevenueTrendChart` in `BiCharts.tsx` uses `onMouseEnter` only (inaccessible to keyboard/touch); mobile tables in `GuidedDemoWorkspace` lack card views.<br>7. Zero tests for 5 marketing pages (`Product`, `Features`, `Solutions`, `Contact`, `SiteFooter`/`CtaBanner`) and no Playwright E2E. | 25 Vitest |

---

### 2.4 `frontend/packages/types` (`@wiflow/types`)
- **Present:** Comprehensive interfaces for Auth/Tenants, Public Captive Portal (M-Pesa, Pesapal checkout, Vouchers), Network Monitoring, Reconciliation, Customers, Packages, Vouchers, Subscriptions, Provisioning, CoA, Daraja Gateways/Payments, Routers/FreeRADIUS, Recovery, and NOC Incidents/Alerts.
- **Missing:**
  - Pesapal ISP dashboard management types (`PesapalGatewayCreatePayload`, `PesapalGatewayReadiness`, `PesapalCredentialRotatePayload`, `PesapalVerificationJob`, `PesapalOperationsSummary`, `ReconciliationUpdatePayload`).
  - Platform Admin write types (`SaasPlanCreatePayload`, `TenantOnboardPayload`, `TenantStatusUpdatePayload`, `TenantSubscriptionUpdatePayload`, Platform Recovery & Platform Alert types).
  - Worker & Queue observability types (`WorkerSummary`, `QueueSummary`).
  - Staff Invitation payload/response types (`InvitationCreatePayload`, `InvitationResponse`).

---

## 3. Backend API Dependency Matrix (Existing APIs Not Yet Wired in UI)

All endpoints below **already exist** in `backend/app/api/v1/` and require **zero new backend features** to integrate into the UI:

| Priority | Backend Module | Unintegrated Endpoints | Target UI Location |
|---|---|---|---|
| **P0** | `payments.py` | `POST /payments/pesapal/gateways`, `POST /payments/pesapal/gateways/{id}/register-ipn`, `GET /payments/pesapal/gateways/{id}/readiness`, `POST /payments/pesapal/gateways/{id}/rotate-credentials`, `GET /payments/pesapal/operations/summary`, `GET /payments/pesapal/verification-jobs`, `GET /payments/pesapal/reversals`, `POST /payments/pesapal/checkout`, `GET /payments/pesapal/intents/{id}/status`, `PATCH /payments/reconciliations/{id}`, `POST /payments/intents/{id}/reconcile` | `isp-dashboard` `/dashboard/payments` |
| **P0** | `tenants.py` | `GET /platform/saas-plans`, `POST /platform/saas-plans`, `POST /platform/tenants`, `PATCH /platform/tenants/{id}/status`, `PUT /platform/tenants/{id}/subscription`, `PATCH /tenants/me/settings` (`logo_url`, `portal_welcome_message`) | `isp-dashboard` `/dashboard/platform` & `/dashboard/settings` |
| **P1** | `auth.py` | `POST /auth/sessions/revoke-all`, `POST /auth/invitations` | `isp-dashboard` `/dashboard/settings` |
| **P1** | `ops.py` | `GET /ops/workers`, `GET /ops/workers/{id}`, `GET /ops/queues`, `GET /ops/platform/recovery/tenants/{id}/operations`, `GET /ops/platform/recovery/tenants/{id}/events`, `POST /ops/platform/recovery/tenants/{id}/sweep`, `POST /ops/platform/recovery/tenants/{id}/provisioning-jobs/{job_id}/replay` | `isp-dashboard` `/dashboard/operations` & `/dashboard/platform` |
| **P1** | `incidents.py` | `GET/POST/PATCH /ops/platform/alerts/channels`, `GET/POST /ops/platform/alerts/inbox`, `GET /ops/platform/alerts/notifications` | `isp-dashboard` `/dashboard/platform` |
| **P2** | `analytics.py` | `GET /analytics/overview` (live charts, full 30-day series, CSV export) | `isp-dashboard` `/dashboard/reports` |
| **P2** | `radius.py` | `POST /radius/accounts/{account_id}/sync` | `isp-dashboard` `/dashboard/customers` |
| **P2** | `subscriptions.py` | `POST /subscriptions/process-outbox`, `POST /subscriptions/sweep-due` | `isp-dashboard` `/dashboard/subscriptions` |
| **P2** | `catalog.py` | `POST /internet-packages/{id}/snapshots`, `GET /internet-packages/snapshots/{id}` | `isp-dashboard` `/dashboard/packages` |

### Backend Gaps Requiring Future Backend Work (Out of Scope for Pure-UI Milestones)
1. **Customer Update / Status Toggle API:** `catalog.py` currently supports customer list/create/contacts/accounts, not `PATCH /customers/{id}`.
2. **Tenant Team / Role Management API:** `auth.py` supports inviting staff (`POST /auth/invitations`), not listing tenant members or updating member roles.
3. **Marketing Lead Capture Endpoint:** No public `POST /marketing/contact` endpoint exists (decide between backend lead endpoint, external form/CRM webhook, or `mailto:` fallback).

---

## 4. Prioritized M14 UI Completion Roadmap

| Milestone | Title | Scope & Deliverables | Dependencies |
|---|---|---|---|
| **M14.2** | **ISP Payments & Pesapal Operations UI + RBAC Alignment** | Wire all 11 missing payment/Pesapal endpoints into `/dashboard/payments` (Pesapal gateway onboarding, IPN sync, readiness status & credential probe, credential rotation, ops summary, verification jobs table, provider reversals ledger, reconciliation `OPEN -> INVESTIGATING -> RESOLVED/DISMISSED` workflow); add `@wiflow/types` Pesapal management contracts; fix `navigation.ts` RBAC gate mismatches; add comprehensive Vitest tests. | None (all backend APIs exist from M13.1–M13.5) |
| **M14.3** | **Platform Admin & Operations Observability UI** | Transform `/dashboard/platform` from read-only list to full Platform Admin console (SaaS Plans CRUD, Onboard Tenant, Tenant Status & Subscription management, Platform Recovery controls, Platform Alert Channels/Inbox/Notifications; fix unconditional non-admin fetch); add Worker & Queue Health tabs to `/dashboard/operations`; add full Vitest suites. | None (all backend APIs exist) |
| **M14.4** | **Live Reports, Settings Completion & Auth Flow Polish** | Replace static `/dashboard/reports` stub with live analytics/operational reporting + date-window toggle + CSV export; complete `/dashboard/settings` (`logo_url`, `portal_welcome_message`, Revoke All Sessions, Staff Invitations); polish `/login` (`?next=`), `/register` (`phone_e164` + verify link), `/reset-password` & `/verify-email` & `/accept-invitation` (`?token=` auto-fill), root `/` redirect/health view; delete unused `module-placeholder.tsx`; add Vitest tests for all 10 currently untested routes. | None (all backend APIs exist) |
| **M14.5** | **Core ISP Workflow Completions (Customers, Packages, Subscriptions)** | Add RADIUS account sync in `/dashboard/customers`, edit modals & snapshot inspector in `/dashboard/packages`, manual outbox/due-subscription sweep triggers & pagination in `/dashboard/subscriptions`; expand thin test suites (currently 1–2 tests each). | None (all backend APIs exist) |
| **M14.6** | **Captive Portal Polish, Accessibility & Full E2E** | Unify `WiFlow` branding, provider-neutral empty state copy, retryable error state distinguishing 404 vs 5xx, WCAG brand-color contrast fallback, WAI-ARIA tabs/radiogroup keyboard navigation, skip-to-content link, and expand Playwright E2E to cover Voucher redemption & SSR fallback. | None |
| **M14.7** | **Marketing & Interactive Demo Alignment** | Add Pesapal alongside M-Pesa across marketing pages, `CaptivePortalPreview`, `WorkflowShowcase`, and `/demo/workspace`; add Dashboard Sign-In header link, `focusArea` query preselection, and legal/trust routes; fix WAI-ARIA tab & `BiCharts` keyboard accessibility + mobile table cards; resolve `ContactForm` submission strategy; add tests for uncovered marketing pages. | Product decision on `ContactForm` submission target (webhook vs `mailto:` vs new backend endpoint) |
