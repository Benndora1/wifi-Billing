# Subscription Automation, Accounting & CoA Operations Guide (Milestone 10)

> **IMPORTANT**: Automated tests verify all subscription state transitions, refund allocation limits, accounting identity/deduplication, watermark math, provisioning retries, CoA target allowlisting, and PostgreSQL RLS on local PostgreSQL. **Live MikroTik RouterOS v7 RFC 5176 UDP 3799 CoA/Disconnect and live FreeRADIUS accounting ingestion have NOT been executed on this development host** and remain mandatory controlled-lab pre-production checks.

---

## 1. Scheduler Role Provisioning (Zero Routine `BYPASSRLS`)

After applying Alembic migration `20261127_0010` in staging/production, run:
```bash
psql "$ADMIN_DATABASE_URL" -f infrastructure/postgres/init-scheduler-role.sql
```
This creates `wiflow_scheduler_definer` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOLOGIN`), grants `SELECT` exclusively on `public.scheduler_tenant_queue`, and transfers ownership of `app_list_tenants_with_pending_outbox(integer)` and `app_list_tenants_with_due_subscriptions(integer)`. Application/worker role `wiflow` remains `NOSUPERUSER NOBYPASSRLS`.

---

## 2. CoA / Disconnect (UDP 3799) Security & Network Controls

- **Target Allowlisting (Fail-Closed)**: Configure `COA_ALLOWED_MANAGEMENT_CIDRS` (e.g., `10.100.0.0/16,100.64.0.0/10` — private WireGuard/management subnets). When `COA_REQUIRE_ALLOWLIST=true` (default) and no CIDRs are configured, CoA dispatch fails closed (`outcome = 'NETWORK_BLOCKED'`).
- **Router Ownership**: CoA targets are resolved exclusively from tenant-owned `network.routers.nas_ip_address` joined to `network.network_sessions.router_id` under PostgreSQL RLS; client-supplied NAS IPs are never accepted.
- **Credential Protection**: `RADIUS_COA_SECRET` (with fallback to `RADIUS_NAS_SECRET`) is stored AES-256-GCM encrypted in `network.router_credentials`, decrypted only in worker RAM, and passed to `radclient` via a mode-0600 temporary file (`-S`) so it never appears in process `argv` or logs.
- **Worker Network Egress**: Firewall the disconnect worker's outbound UDP `3799` strictly to `COA_ALLOWED_MANAGEMENT_CIDRS` over private management tunnel interfaces; block public UDP `3799`.

---

## 3. Accounting Anomalies & Operator Reconciliation

Operators inspect quarantined or low-confidence accounting events via:
- `GET /api/v1/subscriptions/accounting/anomalies?resolution_status=OPEN`
- `POST /api/v1/subscriptions/accounting/anomalies/{anomaly_id}/resolve`

Enable FreeRADIUS `acct_unique` and MikroTik NTP (`Event-Timestamp`) on all production routers so accounting runs at deterministic Tier 1 rather than best-effort Tier 3.

---

## 4. Mandatory Controlled-Lab Pre-Production Checklist

1. Configure MikroTik RouterOS v7 `/radius incoming set accept=yes port=3799` restricted to the WiFiFlow worker's WireGuard/management IP.
2. Verify active Hotspot/PPPoE session receives `Disconnect-ACK` (`outcome = 'ACKED'`) upon subscription expiry, quota exhaustion, or full refund.
3. Verify unreachable router records `outcome = 'TIMED_OUT'` and retries with exponential backoff while RADIUS revocation immediately blocks re-login.
4. Verify live FreeRADIUS `Accounting-Start` activates `FIRST_AUTHENTICATION` subscriptions and `Interim-Update`/`Stop` with 64-bit gigawords accurately enforces `data_allowance_bytes`.
