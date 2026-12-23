# WiFlow — Pesapal API 3.0 Architecture & Operations (Kenya-First)

**Status:** M13.1 Architecture & Provider Abstraction Baseline  
**Scope:** Multi-tenant ISP payment orchestration for Pesapal API 3.0 alongside existing Safaricom M-Pesa Daraja (`MPESA_DARAJA`).

---

## 1. Agreed Design Decisions vs. Assumptions Requiring Pesapal Confirmation

### Agreed Design Decisions (Locked for Phase 1)
1. **Merchant & Settlement Model — Direct Merchant per ISP (Option A):**
   - Each ISP opens and maintains its own Pesapal merchant account, completes its own merchant KYC in Kenya, supplies its own Pesapal API credentials (`consumer_key`, `consumer_secret`), and receives settlement through its own approved settlement arrangements.
   - WiFlow acts strictly as SaaS orchestration software (checkout initiation, status verification, immutable ledger recording, reconciliation, and subscription activation). **WiFlow never collects, holds, or commingles ISP subscriber funds.**
2. **Phase 1 Implementation Scope — Backend + ISP Dashboard First:**
   - Captive portal redirect checkout and MikroTik Walled Garden configuration are explicitly deferred to **Phase 2 (M13.4)**.
3. **Refund Execution — Ledger-Only in Phase 1:**
   - **No automated Pesapal refund API calls in Phase 1.**
   - Per Pesapal API 3.0 documentation: refund requests require merchant approval; a successful API response only confirms receipt of the request (not refund completion); only one refund request is allowed per payment; and mobile-money refunds must be full refunds (while card refunds may be partial).
   - WiFlow retains its append-only `public.payment_refunds` ledger with operator-controlled recording; automated provider refund execution is deferred to a separate, independently verified future scope.

### Production-Readiness Gate (Assumptions Requiring Written Pesapal Confirmation)
- While the Central Bank of Kenya (CBK) directory lists Pesapal Limited as an authorized Payment Service Provider (PSP), that listing alone does **not** establish Pesapal's approval of WiFlow's multi-tenant SaaS operating model.
- **Hard Production Gate:** Before onboarding live production ISPs onto Pesapal, WiFlow must obtain **written confirmation from Pesapal** that independent ISP merchant accounts can be integrated through one SaaS platform, with each merchant's credentials isolated per tenant and each merchant's transactions settled directly to that merchant's own designated account.

---

## 2. Multi-Tenant Security & Credential Architecture

- **Tenant Isolation:** Every `payment_gateway_accounts`, `payment_intents`, `payment_callbacks`, `payments`, `payment_allocations`, `payment_reconciliations`, and `payment_refunds` row is tenant-scoped and enforced by PostgreSQL Row-Level Security (`FORCE RLS`, `SET LOCAL app.current_tenant_id`).
- **Encrypted Credentials at Rest:** Pesapal `consumer_key` and `consumer_secret` are encrypted using WiFlow's existing AES-256-GCM envelope with authenticated additional data (AAD) bound to `(tenant_id, gateway_account_id, key_version)`. Plaintext secrets are never stored in `provider_config_json`, logs, audit records, or API responses.
- **Non-Secret Provider Configuration:** `payment_gateway_accounts.provider_config_json` (JSONB) stores only non-secret provider metadata such as registered `ipn_id`, `ipn_url`, and optional `branch`.
- **Provider-Aware Validation (Database + Adapter):**
  - `MPESA_DARAJA` gateways still strictly require `shortcode` and `shortcode_type` (`PAYBILL` or `TILL`), and Daraja `payment_intents` still strictly require `payer_phone_e164`.
  - `PESAPAL` gateways allow `shortcode` and `shortcode_type` to be `NULL`, and Pesapal `payment_intents` require at least one of `payer_phone_e164` or `payer_email`.
  - Provider credentials are isolated behind separate typed configs (`GatewayCredentialsConfig` vs. `PesapalCredentialsConfig`) dispatched via `PaymentProviderRegistry`.

---

## 3. Pesapal API 3.0 Operational Flow (M13.2 Target)

| Environment | Base URL |
|---|---|
| Sandbox | `https://cybqa.pesapal.com/pesapalv3/api` |
| Production | `https://pay.pesapal.com/v3/api` |

1. **Authentication (`POST /Auth/RequestToken`):**
   - Exchanges the tenant's decrypted `consumer_key` + `consumer_secret` for a JWT Bearer token.
   - **Token Lifetime:** Official Pesapal API 3.0 tokens expire after a **maximum of 5 minutes (300 seconds)**. Tokens must be refreshed before expiry (never cached beyond a safe margin and never logged).
2. **IPN Registration (`POST /URLSetup/RegisterIPN`):**
   - Registers WiFlow's tenant-gateway IPN endpoint (`.../api/v1/payments/callbacks/pesapal/{gateway_account_id}/{callback_secret}`) and returns an `ipn_id` (GUID) required on every order submission.
3. **Hosted Checkout (`POST /Transactions/SubmitOrderRequest`):**
   - Submits `id` (`PaymentIntent.internal_reference`), `currency`, `amount`, `notification_id` (`ipn_id`), `callback_url`, optional `cancellation_url`, and `billing_address` (with at least `email_address` or `phone_number`).
   - Returns `order_tracking_id` (persisted as `PaymentIntent.provider_checkout_request_id`) and `redirect_url` (`HOSTED_REDIRECT` mode).
   - Transitions `PaymentIntent` to `PENDING_CONFIRMATION` only; **never activates a subscription upon order creation or browser redirect**.
4. **Asynchronous IPN Ingestion & Background Authoritative Verification:**
   - Pesapal IPN notifications (`OrderTrackingId`, `OrderMerchantReference`, `OrderNotificationType`) and browser return callbacks **do not carry authoritative payment status**.
   - **No External HTTP Calls Inside Open DB Transactions:** WiFlow's IPN handler validates `callback_secret` (constant-time against `callback_secret_hash`), persists the sanitized `PaymentCallback` notification idempotently, enqueues a background verification task, and returns HTTP `200 OK` immediately.
   - The background worker decrypts the tenant's Pesapal credentials in a short bounded transaction, releases the DB connection, calls `GET /Transactions/GetTransactionStatus?orderTrackingId=...`, and then opens a fresh tenant-scoped RLS transaction to settle or update the intent.
5. **IPN Idempotency:**
   - Repeated IPN deliveries for the same `(tenant_id, provider_code, provider_event_key)` or already-settled `provider_transaction_ref` (`confirmation_code`) must never create duplicate `payments` rows, duplicate allocations, or duplicate subscription activations.
6. **Checkout Return Handling:**
   - The browser return URL (`callback_url`) is untrusted for settlement. It must only query WiFlow's server-side payment status endpoint (backed by authoritative `GetTransactionStatus` verification) and display the verified state. Returning from Pesapal must never independently activate a subscription.

---

## 4. Status Mapping, Reversals & Reconciliation

Pesapal `GetTransactionStatus` `status_code` values map as follows:

| `status_code` | Canonical Label | WiFlow Ledger & Reconciliation Behavior |
|---|---|---|
| `0` | `INVALID` | Do not settle; leave pending or fail/flag for reconciliation depending on intent age. |
| `1` | `COMPLETED` | Verify `merchant_reference == intent.internal_reference`, currency match, and amount comparison (`CONFIRMED`, `UNDERPAID`, or `OVERPAID`); record immutable `Payment` + `OutboxEvent` (only `CONFIRMED`/`OVERPAID` triggers subscription activation). |
| `2` | `FAILED` | Transition `PaymentIntent` to `FAILED`; do not create a `Payment` row or activate service. |
| `3` | `REVERSED` | **Never treat as an ordinary customer refund.** Record a distinct `PaymentRefund(refund_type='PROVIDER_REVERSAL')` (preserving immutable `public.payments`) and open a `PaymentReconciliation` finding for operator investigation. |

---

## 5. Phased Milestone Roadmap

- **M13.1 (This Milestone):** Database migration, provider-aware ORM validation, `PaymentProviderRegistry` + `UnifiedPaymentProvider` abstraction (`PUSH_PROMPT` + `HOSTED_REDIRECT`), `PesapalAdapter` contract boundary (zero live HTTP calls), and architecture documentation.
- **M13.2:** Pesapal API 3.0 live HTTP client (`RequestToken`, `RegisterIPN`, `SubmitOrderRequest`, `GetTransactionStatus`), async IPN ingestion + background verification worker, idempotency, and checkout return status flow.
- **M13.3:** Provider reversal (`REVERSED`) handling, reconciliation sweeps, and ISP Dashboard Pesapal gateway onboarding UI.
- **M13.4 (Phase 2):** Captive portal hosted redirect checkout and MikroTik Hotspot Walled Garden configuration (accounting for Pesapal's checkout domain plus any required card-issuer / 3DS / payment-provider domains—never assuming a single hostname).
