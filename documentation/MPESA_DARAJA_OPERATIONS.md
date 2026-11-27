# M-Pesa Daraja Integration — Security, Operations & Pre-Production Verification

This document covers security controls, operational runbooks, and mandatory pre-production verification for WiFiFlow's Milestone 9 M-Pesa Daraja payment integration.

> **IMPORTANT**: Automated tests in Milestone 9 verify all ledger, idempotency, overpayment, underpayment, late-callback, reconciliation, refund, outbox, and PostgreSQL RLS guarantees against simulated Daraja responses. **Live Safaricom Daraja sandbox and production testing has NOT been executed on the development host** and is mandatory before claiming production readiness.

---

## 1. Architecture & Financial Guarantees

- **Vendor-Neutral Adapter**: All Safaricom Daraja HTTP communication is isolated inside `app/integrations/payments/mpesa/daraja.py` behind `PaymentProviderAdapter` (`app/integrations/payments/base.py`).
- **STK Push Is Never Settlement**:
  - `POST /api/v1/payments/stk-push` persists `public.payment_intents` with `status = 'INITIATING'`, closes the DB transaction, calls Daraja, and transitions to `PENDING_CONFIRMATION` (never `CONFIRMED`) or `FAILED`.
  - Browser redirects or polling responses never confirm payments.
- **Immutable Financial Ledger**:
  - `public.payments`, `public.payment_allocations`, `public.receipts`, and `public.payment_refunds` enforce PostgreSQL `FORCE ROW LEVEL SECURITY` with **no `UPDATE` policy** (append-only).
  - Corrections, refunds, and reversals are recorded as append-only rows in `public.payment_refunds` and `public.payment_reconciliations`, never by mutating `public.payments`.
- **Overpayment Policy (Option 1)**:
  - When `paid_amount > expected_amount`, the payment is recorded with `settlement_status = 'OVERPAID'` and `payment_intents.status = 'CONFIRMED'`.
  - `expected_amount` is allocated to `PACKAGE_PURCHASE` and `paid_amount - expected_amount` is allocated to `OVERPAYMENT_CREDIT` (linked to `customer_id` and `tenant_id`).
  - `payment.confirmed` is emitted to `public.outbox_events` in the same DB transaction so downstream provisioning is not blocked, and an `OPEN` `OVERPAYMENT_EXCESS` reconciliation item is created.
  - Excess customer credit is **never automatically refunded or consumed**; it remains available until an explicit, auditable business action is taken.
- **Underpayment & Late Callbacks**:
  - Underpayments (`paid_amount < expected_amount`) record `settlement_status = 'UNDERPAID'`, set intent to `RECONCILIATION_REQUIRED`, open `UNDERPAYMENT_SHORTFALL`, and emit `payment.reconciliation_required` (never `payment.confirmed`).
  - Late callbacks (after intent expiry) preserve the immutable `payments` row, open `LATE_CALLBACK`, and emit `payment.reconciliation_required`.
- **Decoupled Downstream Provisioning**:
  - Payment callback processing commits immutable ledger records and `public.outbox_events` (`PENDING`) atomically without coupling to subscription activation or FreeRADIUS provisioning (Milestone 10).

---

## 2. Callback Trust Model, Independent Verification & Log Redaction

1. **Exact Trust Model**:
   - Safaricom Daraja STK Push callbacks do **not** carry a cryptographic HMAC signature header.
   - The per-gateway `callback_secret` embedded in `POST /api/v1/payments/callbacks/mpesa/{gateway_account_id}/{callback_secret}` is a **bearer routing/filtering credential only** — it prevents unauthenticated noise and binds the request to a tenant gateway, but **does not independently prove that Safaricom originated the payload**.
   - Therefore, every incoming Daraja callback is treated as an **unverified notification** and MUST be independently verified via **Daraja STK Push Query** (`adapter.query_transaction_status`) **strictly outside any open database transaction** before creating `public.payments`, `public.payment_allocations`, `public.receipts`, or `payment.confirmed` outbox events.
   - **Verification Outcomes**:
     - **Verified (`reachable=True, settled=True, result_code=0`)** with matching transaction ref and amount (when returned by provider): settles atomically in PostgreSQL.
     - **Contradicted / Fabricated (`failed=True` on a `ResultCode=0` callback, or mismatched receipt/amount)**: rejected without settlement; intent moves to `RECONCILIATION_REQUIRED`, an `OPEN` `STATUS_QUERY` reconciliation item and `payment.reconciliation_required` outbox event are created, and `payment.callback_verification_failed` is audited.
     - **Unavailable / Inconclusive (`reachable=False` or still pending)**: **never treated as successful**; zero ledger/outbox confirmation writes; `payment_callbacks.processed_at` remains `NULL` for safe retry, intent moves to `RECONCILIATION_REQUIRED`, and `payment.callback_verification_inconclusive` is audited.
2. **Encryption at Rest**:
   - `consumer_key`, `consumer_secret`, `passkey`, and `callback_secret` are serialized to JSON and encrypted with AES-256-GCM (`CREDENTIAL_ENCRYPTION_KEY`) using AAD bound to `(tenant_id, gateway_account_id, 'MPESA_DARAJA', key_version)`.
   - **NEVER** store real Safaricom Daraja credentials while the placeholder development `CREDENTIAL_ENCRYPTION_KEY` is configured.
3. **Callback Secret Redaction (Application, Reverse Proxy & Monitoring)**:
   - **Application & Uvicorn Logs**: `CallbackSecretRedactionFilter` and `redact_sensitive_urls` in `backend/app/core/logging.py` automatically mask `/payments/callbacks/mpesa/<uuid>/<secret>` to `/payments/callbacks/mpesa/<uuid>/[REDACTED]` across root, `uvicorn.access`, and `httpx` loggers.
   - **Nginx Reverse Proxy** (mandatory in staging/production):
     ```nginx
     map $request_uri $redacted_request_uri {
         ~^(/api/v1/payments/callbacks/mpesa/[0-9a-fA-F-]+/)[^/?#]+(.*)$ "$1[REDACTED]$2";
         default $request_uri;
     }
     log_format wiflow_redacted '$remote_addr - $remote_user [$time_local] '
                                '"$request_method $redacted_request_uri $server_protocol" '
                                '$status $body_bytes_sent "$http_referer" "$http_user_agent"';
     access_log /var/log/nginx/access.log wiflow_redacted;
     ```
   - **Monitoring / APM (Sentry, OpenTelemetry, Datadog)**: Configure `before_send` / span attribute scrubbers to apply the same regex `(/payments/callbacks/mpesa/[0-9a-fA-F-]+/)[^\s"'?#]+` -> `\1[REDACTED]` on `http.url`, `http.target`, and breadcrumb URLs.
   - **Network Defense-in-Depth**: Terminate TLS at the ingress proxy and restrict `/api/v1/payments/callbacks/mpesa/*` to Safaricom Daraja egress IP ranges in staging/production where supported.
4. **API & Audit Redaction**:
   - OAuth bearer tokens, `consumer_key`, `consumer_secret`, `passkey`, `credentials_ciphertext`, `credentials_nonce`, and `callback_secret_hash` are never returned in API responses or written to logs/audit trails.

---

## 3. Reconciliation & Refunds Runbook

- **Operator Reconciliation for Unverified Callback Metadata (Amount, Receipt, Phone, Overpayment Claims)**:
  1. When Daraja STK Push Query confirms `ResultCode = 0` (`settled = True`) but callback metadata is missing, mismatched against `PaymentIntent` (e.g., phone mismatch), or claims an overpayment without independent provider amount verification, WiFiFlow **preserves the confirmed provider status** and routes the intent to `RECONCILIATION_REQUIRED` with an `OPEN` reconciliation item (`STATUS_QUERY` or `OVERPAYMENT_EXCESS`).
  2. Operator logs into the **Safaricom M-Pesa Organization Portal / Daraja Transaction Status API** using the `CheckoutRequestID`, `MerchantRequestID`, and timestamp from `payment_callbacks.sanitized_payload_json`.
  3. Operator verifies the authoritative M-Pesa `ReceiptNumber`, actual `PaidAmount`, and `MSISDN` from Safaricom's statement.
  4. Operator records the auditable resolution via `POST /api/v1/payments/reconciliations/manual` (`payments.reconcile`) citing the verified M-Pesa receipt and actual settled amount, and only after confirmation recognizes any overpayment credit or refund.
- **Missing/Delayed Callbacks**: Call `POST /api/v1/payments/intents/{intent_id}/reconcile` (`payments.reconcile`) to query Daraja STK Push status outside any DB transaction and record a `STATUS_QUERY` reconciliation record.
- **Overpayment Excess / Underpayment Shortfall / Late Callbacks**: Review open items via `GET /api/v1/payments/reconciliations` and resolve with an auditable reason via `POST /api/v1/payments/reconciliations/manual`.
- **Refunds & Provider Reversals**: Record via `POST /api/v1/payments/{payment_id}/refunds` (`payments.refund`). The backend enforces `sum(refunds) <= payment.amount` and emits `payment.refund_recorded` to `public.outbox_events`.

---

## 4. Mandatory Pre-Production Controlled-Sandbox Verification Checklist

Before enabling live M-Pesa billing in staging or production, execute and record results for all items below against Safaricom Daraja Sandbox (and then Production with a small KES 1 live test):

1. Configure a non-placeholder `CREDENTIAL_ENCRYPTION_KEY` (32 random bytes, URL-safe base64) in the secret manager.
2. Register a tenant `payment_gateway_account` with Daraja Sandbox Paybill/Till credentials and HTTPS `callback_base_url`.
3. Trigger `POST /api/v1/payments/stk-push` with `Idempotency-Key` and verify:
   - Daraja OAuth token generation succeeds (`200 OK`).
   - STK Push prompt appears on test MSISDN and intent moves to `PENDING_CONFIRMATION`.
   - Replaying the same `Idempotency-Key` returns the same intent without triggering a second STK prompt.
4. Complete the STK Push on the handset and verify:
   - Daraja delivers `POST /api/v1/payments/callbacks/mpesa/{gateway_account_id}/{callback_secret}` over HTTPS.
   - `payments`, `payment_allocations`, `receipts`, and `outbox_events` (`payment.confirmed`) are created atomically.
   - Replaying the exact Daraja callback payload returns `200 OK` (`already_processed = true`) with zero duplicate rows.
5. Cancel an STK Push on the handset (`ResultCode = 1032`) and verify intent transitions to `FAILED` with zero `payments` or `outbox_events`.
6. Execute `POST /api/v1/payments/intents/{intent_id}/reconcile` against a Daraja Sandbox `CheckoutRequestID` and verify status-query parsing.
