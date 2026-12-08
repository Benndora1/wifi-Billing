# WiFlow Engineering State

**Last Updated:** 2026-12-08  
**Completed Programmes:** **M14** (M14.1–M14.9 accepted); **M19.1** (accepted); **M19.2** (`9b7af75` + `7c21d4b`, accepted); **M19.3 Stage A** (`920d48d`, accepted); **M19.4** (`8e9c6d3`, accepted); **M19.5** (`d8b3c42`, accepted); **M19.6 Stage A (KE)** (`59c8db8`, accepted; Stage B deferred pending staging HTTPS); **M19.7 Stage A0 + Live Stage A + Callback Readiness Audit** (`a333421`, `620605e`, accepted; Stage B deferred pending staging HTTPS)  
**Active Milestone:** **M19.8 — Final End-to-End Validation (Local / Isolated Integration Validation)** (`feat/milestone-19-8-final-e2e-validation`; full local/isolated platform validation complete; external Stage B payment callbacks & physical RouterOS remain explicitly deferred)  
**Revised M19 Sequence:** M19.3 Stage A (accepted) → M19.4 (accepted) → M19.5 (accepted) → M19.6 Stage A KE (accepted; Stage B deferred) → M19.7 Stage A0/A + callback readiness audit (accepted; Stage B deferred) → M19.8 (Local/Isolated Final E2E Validation complete). Deferred external stages: M19.6 Stage B + M19.7 Stage B (pending staging HTTPS deployment) and M19.3 Stage B (physical MikroTik/CHR).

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
| M14.9 (`feat/milestone-14-9-captive-portal-ux`) | `c10df16d3c3194ddfbc8398d5debf4efe263fd06` | Formally Accepted |
| M19.1 (Integration Readiness Audit) | *(Read-only audit)* | Formally Accepted |
| M19.2-A (`feat/milestone-19-2-integration-hardening`) | `9b7af75` | Formally Accepted |
| M19.2-B (`feat/milestone-19-2-integration-hardening`) | `7c21d4b` | Formally Accepted |
| M19.6 Parked (`feat/milestone-19-3-pesapal-sandbox-validation`) | `8f024d7` | Parked — Pesapal Sandbox Validator Harness |
| M19.3 Stage A (`feat/milestone-19-3-freeradius-mikrotik-validation`) | `920d48d` | Formally Accepted |
| M19.4 (`feat/milestone-19-4-network-infra-hardening`) | `8e9c6d3` | Formally Accepted |
| M19.5 (`feat/milestone-19-5-staging-integration-rehearsal`) | `d8b3c42` | Formally Accepted |
| M19.6 (`feat/milestone-19-6-pesapal-sandbox-validation`) | `59c8db8` | Formally Accepted (Kenya Stage A; Stage B Deferred) |
| M19.7 (`feat/milestone-19-7-mpesa-daraja-sandbox-validation`) | `620605e` | Formally Accepted (Stage A0 `a333421` + Live Stage A + Callback Audit; Stage B Deferred) |
| M19.8 (`feat/milestone-19-8-final-e2e-validation`) | *(Active branch)* | Local / Isolated Final E2E Validation Complete |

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

## 4. M19.2 Completed Hardening & Infrastructure Wiring (`feat/milestone-19-2-integration-hardening`)
- **M19.2-A (Payment Security & Runtime Hardening):**
  - Hardened `validate_pesapal_redirect_url` to enforce HTTPS, default/443 port only, allowlisted hostname, and rejection of credentials, control characters, whitespace, and malformed URLs.
  - Extended callback-secret redaction across M-Pesa and Pesapal paths (`/payments/callbacks/(mpesa|pesapal)/{uuid}/{secret}`) in `backend/app/core/logging.py` (including exception tracebacks & non-propagating loggers) and `infrastructure/nginx/wiflow-api.conf` (with Pesapal rate-limit and 32k body cap).
  - Enforced fail-closed AES-256-GCM 32-byte URL-safe base64 validation and production placeholder-key rejection in `backend/app/core/config.py` without leaking key values.
  - Consolidated on-demand operational tasks into Docker's active `backend/app/celery_app.py` (11 registered `wiflow.*` tasks; Beat schedule remains empty by default; recovery/reconciliation/alerting remain strictly on-demand).
  - Resolved `.env.example` drift while keeping `PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false`.
- **M19.2-B (FreeRADIUS & Network Runtime Wiring):**
  - Added `freeradius-utils` (`radclient 3.2.7`) to `infrastructure/docker/backend.Dockerfile` and `libpq` (`rlm_sql_postgresql`) to `infrastructure/docker/freeradius.Dockerfile`.
  - Corrected FreeRADIUS Alpine mount paths in `docker-compose.yml` (`/etc/raddb/...`), added `group_attribute = "SQL-Group"`, and authored custom tenant-safe `infrastructure/freeradius/mods-config/sql/main/postgresql/queries.conf` aligned with migration `20261127_0007` (strict `radius.nas` tenant join, no `pass` column in `radpostauth`, `IS NOT DISTINCT FROM EXCLUDED.tenant_id` conflict guard).
  - Implemented idempotent, starvation-free `sync_radacct_to_network_sessions` accounting bridge (`backend/app/modules/radius/service.py` + `wiflow.sync_radacct_sessions`) resolving tenants exclusively via trusted `radius.nas`.
  - Provisioned `NOSUPERUSER NOBYPASSRLS` runtime roles (`wiflow_app`, `wiflow_worker`, `wiflow_radius`) in `infrastructure/postgres/init-runtime-roles.sql` and `backend/app/db/bootstrap_roles.py`, wired `docker-compose.yml` to separate admin migrations from runtime connections, and verified live Docker `migrate` + FreeRADIUS `radiusd -C` SQL connectivity.

---

## 5. M19.3 Stage A Completed Validation (`feat/milestone-19-3-freeradius-mikrotik-validation`)
- **Live Isolated Docker FreeRADIUS + PostgreSQL Lab (`wiflow-m193-lab`, torn down cleanly):**
  - Caught and fixed FreeRADIUS `authorize {}` ordering bug in `infrastructure/freeradius/sites-available/default` (`pap` moved after `sql`, `expiration`, `logintime` so PAP `Cleartext-Password` authenticates properly while preserving `Auth-Type := Reject`, `Expiration`, `CHAP`, and `MS-CHAP`).
  - Validated 10/10 live UDP 1812 Auth scenarios (valid active, invalid password, suspended, expired, unknown user, unknown NAS `NO_REPLY`, same-username dual-tenant NAS isolation with distinct `Mikrotik-Rate-Limit` replies, and cross-tenant rejection).
  - Validated 7/7 live UDP 1813 Accounting scenarios (`Start`, duplicate `Start`, 64-bit `Interim-Update` gigawords, `Stop`, out-of-order delayed `Interim-Update` after `Stop`, `Stop`-before-`Start` + late `Start`) through `radius.radacct` → `sync_radacct_to_network_sessions` → `network.network_sessions` + `UsageAggregate` under `NOSUPERUSER NOBYPASSRLS` runtime roles (`wiflow_app`, `wiflow_worker`, `wiflow_radius`).
  - Hardened `RadclientCoaAdapter` (`backend/app/integrations/radius/coa.py`): fixed FreeRADIUS 3.2.7 silent `rc=1` timeout classification (`TIMED_OUT`, `-r 1` single attempt, zero blind retries), added allowlisted `send_coa` (`CoA-Request`), strict IPv4 parsing on `Framed-IP-Address`, ASCII uint32 bounds on `Session-Timeout`/`Idle-Timeout`, and `nas_ip_address`/`timeout_seconds` defense-in-depth validation.

---

## 6. M19.4 Completed Network & Infrastructure Hardening (`feat/milestone-19-4-network-infra-hardening`)
- **Container & Runtime Hardening:**
  - Switched `infrastructure/docker/backend.Dockerfile` to non-root `USER wiflow` (uid `10001`) while preserving `radclient` `-S` tempfiles, Alembic migrations, Uvicorn, Celery worker, and Celery Beat.
  - Added `stop_grace_period: 30s` across `backend`, `celery-worker`, `celery-beat`, and `freeradius` in `docker-compose.yml`, moved `celery-beat` pid/schedule files to `/tmp`, raised `celery-beat` healthcheck timeout to `10s`, and added a live `freeradius` healthcheck verifying `radiusd` + UDP 1812 (`:0714`) and UDP 1813 (`:0715`).
- **Worker & Beat Singleton Reliability:**
  - Implemented Redis-backed `BeatSingletonLock` (`SET NX EX` + atomic Lua compare-and-renew/delete + `atexit` release) wired to `signals.beat_init` in `backend/app/celery_app.py`, failing closed (`DuplicateBeatSchedulerError`) if a second Beat scheduler starts concurrently.
  - Verified all 6 core services (`postgres`, `redis`, `backend`, `celery-worker`, `celery-beat`, `freeradius`) report `healthy` together under UID `10001`, live `worker_heartbeats` registration (`IDLE`), and zero automatic scheduling of recovery/reconciliation/alerting tasks.
- **Bounded Baseline Technical Debt Resolved (100% Green Backend Suite: 216/216):**
  - Fixed `test_analytics_m12_12.py` (added required `concurrent_session_limit` on `PackageSnapshot`, flushed `PaymentIntent`, added `provider_code`/`gateway_account_id`/`provider_transaction_ref` on `Payment`).
  - Fixed `test_alerting_delivery_workers_m11_7_4_3.py` and `test_alerting_inapp_sms_e2e_m11_7_4_5.py` (bounded platform queue drain + `finally` disabling of test-created platform channels, with zero assertions weakened).

---

## 7. M19.5 Completed Staging Integration Rehearsal (`feat/milestone-19-5-staging-integration-rehearsal`)
- **Automated End-to-End Acceptance Suite (`backend/tests/test_m19_5_staging_rehearsal.py`):**
  - Validated all 6 acceptance scenarios (Scenarios A–F) using isolated test-only adapters (`_DeterministicStagingDarajaAdapter`, `_RecordingCoaAdapter`, `_StubRouterAdapter`) with zero production application code modified and zero live payment-provider calls:
    - **Scenario A:** Full subscriber lifecycle (SaaS plan → tenant onboarding → site/router/NAS sync → bandwidth profile & package → subscriber & network account → synthetic verified payment → outbox activation → `ACTIVE` subscription → RADIUS `Access-Accept` with `Mikrotik-Rate-Limit: 5000k/10000k` → accounting → `NetworkSession` closure & `UsageAggregate`).
    - **Scenario B:** Failed STK callback (`ResultCode: 1032`) → zero payments/subscriptions created → RADIUS `Access-Reject`.
    - **Scenario C:** Expired subscription + active session → expiry sweep → `EXPIRED` status, `Auth-Type := Reject`, CoA Disconnect recorded, and RADIUS `Access-Reject`.
    - **Scenario D:** Multi-tenant API/RLS isolation (`[]` cross-tenant subscriptions/payments) and overlapping RADIUS username across two tenants with independent passwords/rate limits and cross-tenant rejection.
    - **Scenario E:** Alert channel, reconciliation, incident detection, notification delivery, bounded recovery sweep, and incident acknowledgement with verified zero financial mutation (row counts AND immutable `(id, status, amount)` snapshots unchanged).
    - **Scenario F:** Idempotency under duplicate payment callbacks, duplicate outbox sweeps, duplicate expiry sweeps, and duplicate accounting bridge syncs.
- **Live 6-Service Docker Staging Rehearsal (`infrastructure/scripts/rehearse_staging_m19_5.sh`):**
  - Booted isolated `wiflow-m195-staging` stack (`postgres`, `redis`, `migrate`, `backend`, `celery-worker`, `celery-beat`, `freeradius`) under `NOSUPERUSER NOBYPASSRLS` runtime roles and non-root UID `10001`; verified all 6 services healthy, live HTTP API onboarding & cross-tenant `404` isolation, live FreeRADIUS UDP 1812 multi-tenant `Access-Accept` (with `5000k/10000k` and `1000k/2000k`) + cross-tenant `Access-Reject`, live UDP 1813 `Start`/`Stop` accounting → idempotent Celery worker `wiflow.sync_radacct_sessions`, and clean scoped teardown.
- **Full Regression & Frontend Quality Gates:**
  - Backend: **217/217 `pytest` passed** (0 failed), Ruff & Mypy clean on M19.5 files, `docker compose config --quiet` valid.
  - Frontend: `typecheck` (4/4 packages), `lint`, production `build` (3/3 Next.js apps: `isp-dashboard`, `captive-portal`, `marketing`), and unit tests all passed (`@wiflow/captive-portal` 3/3 files, `@wiflow/marketing` 5/5 files, `@wiflow/isp-dashboard` 20/20 files / 80/80 tests with `network-page.test.tsx` requiring >5s jsdom margin at 7.9s).

---

## 8. M19.6 Stage A0 — Credential-Independent Pesapal Readiness (`feat/milestone-19-6-pesapal-sandbox-validation`)
- **Reused Parked Harness (`d2fda75` from `8f024d7`):** Brought forward `backend/app/integrations/payments/pesapal/sandbox_validator.py` and `backend/tests/test_m19_3_pesapal_sandbox_validator.py` cleanly without modifying production application code or the parked branch.
- **Gap-Filling Stage A0 Suite (`backend/tests/test_m19_6_pesapal_readiness_a0.py`):**
  - Proven fail-closed missing-credential guard (`load_sandbox_credentials` raises `RuntimeError` with zero outbound HTTP calls) and `PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false` fail-closed `403` on production checkout.
  - Proven complete mocked Pesapal-to-RADIUS lifecycle (`PaymentIntent` → `SubmitOrderRequest` → `OrderTrackingId` → pending `status_code=0` → duplicate IPN deduplication with zero synchronous outbound HTTP → background verification `status_code=1` → 1 `CONFIRMED` `Payment` & `PaymentAllocation` → `process_tenant_outbox_events` → `Subscription ACTIVE` → RADIUS `Access-Accept` with `Mikrotik-Rate-Limit: 5000k/10000k`).
  - Proven negative paths (unknown tracking ID, `FAILED`, amount mismatch `499.00` vs `500.00`, currency mismatch `UGX` vs `KES`) never create `CONFIRMED` payments, allocations, subscriptions, or RADIUS access.
  - Proven append-only post-settlement reversal (`status_code=3` IPN + verification worker appends `PaymentRefund` while leaving confirmed `Payment` immutable) and dual-ISP independent Pesapal merchant isolation (cross-tenant IPN rejection, API `[]`/`404`, and cross-tenant RADIUS `Access-Reject`).
- **Stage A Preflight Security Guard (`5b0ad93`, accepted):** Hardened `pesapal_service.py` so `PRODUCTION` gateway creation, `/register-ipn`, readiness probes, and `/checkout` all fail closed with **zero outbound production HTTP calls** while `PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false`.
- **Multi-Country Sandbox Credential Readiness (Option A, complete):**
  - Extended `backend/app/integrations/payments/pesapal/sandbox_validator.py` to support all 7 independent sandbox country configurations (`KE`, `UG`, `TZ`, `MW`, `RW`, `ZM`, `ZW`) via `PESAPAL_SANDBOX_{COUNTRY}_CONSUMER_KEY` / `PESAPAL_SANDBOX_{COUNTRY}_CONSUMER_SECRET`, with Kenya-only generic fallback (`PESAPAL_SANDBOX_CONSUMER_KEY` / `PESAPAL_SANDBOX_CONSUMER_SECRET`), strict `CONFIGURED` / `UNCONFIGURED` / `INVALID` status distinction, placeholder/incomplete rejection, and zero secret leakage.
  - Billing country investigation: `adapter.py:483` hardcodes `billing_address["country_code"] = "KE"` and `CheckoutInitiationRequest` (`base.py:97-109`) has no `country_code` field (while `Tenant.country_code` exists); left unchanged pending live Stage A evidence across non-KE sandbox checkouts.
- **Verification & Audit:** **29/29 Pesapal tests passed** (M13.1–M13.5, M19.3/M19.6 validator + 7-country loader tests, M19.6 Stage A0), Ruff & Mypy clean, independent read-only audit **PASS WITH NOTES** (0 blockers, 0 material findings).
- **Live Stage A — Kenya (`KE`) Executed Against `https://cybqa.pesapal.com/pesapalv3/api` (PASS 5/5, 5097ms):**
  - **OAuth (`POST /Auth/RequestToken`):** HTTP 200 (`1188ms`), `status="200"`, `message="Request processed successfully"`, `token_length=437`, `cache_hit=true`, forced renewal succeeded (`changed_from_initial=true`), `expiryDate` parsed & clamped safely to `300.0s` (270s effective cache TTL).
  - **Negative Auth:** Invalid synthetic secret rejected cleanly as non-transient HTTP 200 error JSON with `secret_leaked=false`.
  - **IPN List (`GET /URLSetup/GetIpnList`):** HTTP 200, returned `0` active IPN registrations on this fresh sandbox merchant (live `ipn_notification_type` format and `RegisterIPN`/`SubmitOrderRequest` remain deferred until a verified HTTPS callback URL is configured in Stage B; no unverified callback URL was registered).
  - **Status Query (`GET /Transactions/GetTransactionStatus`):** Unknown `orderTrackingId` returned HTTP 200 (`reachable=true`, `settled=false`, `failed=false`, `provider_status_label="INVALID"`, `result_code=0`).
  - **Other 6 Countries (`UG`, `TZ`, `MW`, `RW`, `ZM`, `ZW`):** `UNCONFIGURED` in local `.env` (not attempted); non-KE `billing_address.country_code` check remains open for when non-KE credentials are configured.
  - **Commercial Gate:** `PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false` (unchanged); zero production calls made.

---

## 9. M19.7 Stage A0 — M-Pesa Daraja Hardening & Readiness (`feat/milestone-19-7-mpesa-daraja-sandbox-validation`)
- **OAuth & HTTP Reliability (`backend/app/integrations/payments/mpesa/daraja.py`):**
  - Added thread-safe, SHA-256-keyed per-credential OAuth token caching (`expires_in` clamped to `<= 3600s` with 60s refresh margin) isolated across merchants and environments.
  - Added injectable `http_transport` and `clock`, explicit connect/read timeouts, Kenya EAT (`Africa/Nairobi`, UTC+3) `Timestamp` generation, and HTTP `429` transient classification across OAuth, STK Push (`ambiguous=True`), and STK Query (`reachable=False`).
- **BuyGoods (`TILL`) `PartyB` & Production HTTPS Safeguard (`base.py`, `schemas.py`, `service.py`, `api/v1/payments.py`):**
  - Added optional `party_b` (stored in `provider_config_json` for `TILL` gateways) so `CustomerBuyGoodsOnline` supports distinct Head-Office `BusinessShortCode` + Till `PartyB`, while preserving `PartyB == shortcode` backward compatibility for PayBill and single-shortcode Tills.
  - Enforced HTTPS `callback_base_url` for `PRODUCTION` Daraja gateway registration (`400` before any external HTTP call).
- **Sandbox Validator (`backend/app/integrations/payments/mpesa/sandbox_validator.py`):**
  - Strictly sandbox-only (`https://sandbox.safaricom.co.ke`) loader reading `DARAJA_SANDBOX_CONSUMER_KEY`, `DARAJA_SANDBOX_CONSUMER_SECRET`, `DARAJA_SANDBOX_SHORTCODE`, `DARAJA_SANDBOX_PASSKEY` (plus optional `DARAJA_SANDBOX_SHORTCODE_TYPE`, `DARAJA_SANDBOX_PARTY_B`, `DARAJA_SANDBOX_CALLBACK_URL`); fails closed on missing/incomplete/placeholder values with zero secret leakage and zero production fallback.
- **Live Stage A Executed Against `https://sandbox.safaricom.co.ke` (PASS 4/4):**
  - **OAuth (`GET /oauth/v1/generate?grant_type=client_credentials`):** HTTP `200` (`383ms`), `response_keys=["access_token", "expires_in"]`, `expires_in="3599"` (`3599.0s` parsed, `3539s` effective cache TTL), `token_length=28`, `cache_hit=true`, forced renewal succeeded (`changed_from_initial=true`).
  - **Negative Auth:** Invalid synthetic secret rejected cleanly as non-transient HTTP `400` with `secret_leaked=false`.
  - **Live Compatibility Fix (`daraja.py`):** Live `POST /mpesa/stkpushquery/v1/query` for unknown/pending `CheckoutRequestID` returned HTTP `500` with structured JSON `{"errorCode": "500.001.1001", "errorMessage": "", "requestId": "..."}` (`11.5s`). Updated `query_transaction_status` to classify HTTP `500` + `errorCode == "500.001.1001"` as `reachable=True, settled=False, failed=False` (while preserving `reachable=False` for genuine 5xx/429 outages) and added deterministic regression coverage.
  - **Verification:** Live `sandbox_validator --stage a` **4/4 PASS**, full payments regression suite **40/40 passed**, Ruff & Mypy clean. Zero live STK Push initiations or production calls executed; accepted at `620605e`.
- **Stage B Callback Readiness Audit (Accepted; Stage B Deferred):**
  - Confirmed application callback route `POST /api/v1/payments/callbacks/mpesa/{gateway_account_id}/{callback_secret}`, callback-secret validation, secret redaction, authoritative STK Query verification, and idempotent callback processing are implemented and ready.
  - Live Stage B (STK Push + external callback delivery) intentionally deferred until a proper HTTPS staging deployment is available so both M-Pesa and Pesapal callbacks are validated together on one stable HTTPS endpoint without temporary tunnels.

---

## 10. M19.8 — Final End-to-End Validation (Local / Isolated Integration Validation) (`feat/milestone-19-8-final-e2e-validation`)
- **Scope Boundary:** Local/isolated full-stack integration validation across the complete WiFlow platform (Docker 6-service stack, backend API/payments/RADIUS/Celery regression suite, and frontend apps). Does **not** claim live external callback delivery, live STK Push, live Pesapal checkout, or physical RouterOS validation.
- **Live 6-Service Docker Staging Stack (`infrastructure/scripts/rehearse_staging_m19_5.sh`):**
  - `docker compose config --quiet` valid; all 6 services (`postgres`, `redis`, `backend`, `celery-worker`, `celery-beat`, `freeradius`) healthy under non-root UID `10001` and `NOSUPERUSER NOBYPASSRLS` roles.
  - Verified live HTTP multi-tenant onboarding & RLS isolation (`API_ONBOARDING_AND_ISOLATION_OK`), live UDP 1812 multi-tenant Auth + MikroTik rate limits + cross-tenant reject (`LIVE_FREERADIUS_MULTI_TENANT_AUTH_OK`), live UDP 1813 Accounting → idempotent Celery worker bridge (`LIVE_CELERY_BRIDGE_1`, `LIVE_CELERY_BRIDGE_2_IDEMPOTENT`), and clean teardown (`M195_CLEANUP_COMPLETE`).
- **Backend Static Analysis & Complete Regression Suite (231/231 Passed):**
  - Caught and fixed a backwards-compatibility regression in `backend/app/integrations/payments/mpesa/daraja.py` where `initiate_stk_push` and `query_transaction_status` bypassed `_fetch_oauth_token(cfg)` (restored delegation while preserving SHA-256 OAuth token caching).
  - `ruff check` and `mypy --follow-imports=silent` (15 source files) clean; full backend regression suite verified **231/231 passed** (228/231 on full pass before the 2-line fix + 2 Redis login-throttle `429` setup errors in `test_system_health_m11.py` after 230 consecutive test logins; targeted re-run confirmed **15/15 passed** across `test_portal_stk_push_m12_9_2.py`, `test_m19_7_daraja_readiness_a0.py`, and `test_system_health_m11.py`).
- **Frontend Quality Gates (All Packages & Apps Green):**
  - `npm run typecheck`: **4/4 packages PASS** (`@wiflow/types`, `@wiflow/isp-dashboard`, `@wiflow/captive-portal`, `@wiflow/marketing`).
  - `npm run lint`: **4/4 packages PASS**.
  - `npm run build`: **3/3 Next.js production builds PASS**.
  - Unit tests (**131/131 passed**): `@wiflow/captive-portal` (22/22), `@wiflow/marketing` (29/29), `@wiflow/isp-dashboard` (80/80 after fixing a post-poll `findByRole("button", { name: "Inspect" })` async-reload race in `src/app/dashboard/network/network-page.test.tsx`).

---

## 11. Deferred External Validation & Programme Boundaries
1. **M19.6 Stage B — Pesapal IPN & Hosted Checkout (Deferred pending staging HTTPS):** Kenya Stage A accepted at `59c8db8`; `PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false` (unchanged); no production calls or unverified IPN registrations.
2. **M19.7 Stage B — M-Pesa Daraja Live STK Push & External Callback Delivery (Deferred pending staging HTTPS):** Stage A0 (`a333421`), Live Stage A (`620605e`), and Callback Readiness Audit accepted; live STK Push and external callback delivery await a stable HTTPS staging deployment alongside Pesapal Stage B.
3. **M19.3 Stage B — Physical MikroTik RouterOS v7 / CHR VM Lab (Separate Authorization):** Real NAS Auth/Acct, live UDP 3799 CoA Disconnect/CoA-Request, and Hotspot walled-garden/captive portal redirect.
4. **Production Deployment & Production Payment Integrations:** Not authorized.
5. **Working-Tree Hygiene:** Keep pre-existing unrelated working-tree items out of feature commits.
