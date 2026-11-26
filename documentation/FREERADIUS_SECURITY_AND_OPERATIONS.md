# FreeRADIUS Security & Operations Guide

**Milestone:** 7 — FreeRADIUS Integration  
**Status:** Development baseline — **NOT production-ready until controlled-lab verification passes**

> **UNVERIFIED ON DEVELOPMENT HOST:** Live FreeRADIUS 3.2.x and MikroTik RouterOS v7 integration over UDP `1812` / `1813` has **not** been executed on this development host (Docker and lab hardware are not installed locally). **Do not claim production readiness until every controlled-lab test in Section 5 has passed and been recorded.**

---

## 1. Credential Policy (`Cleartext-Password` vs `NT-Password`)

- **Initial Compatibility Choice:** WiFiFlow starts with `Cleartext-Password` in `radius.radcheck` to support MikroTik Hotspot (CHAP/PAP) and PPPoE (CHAP/MS-CHAPv2).
- **`NT-Password` Support:** `sync_network_account_to_radius` preserves explicit `password_attribute="NT-Password"` for MS-CHAPv2-only deployments that store NT hashes instead of cleartext network credentials.
- **Strict Separation from Application Passwords:** Network account credentials (`radius.radcheck`) are completely separate from WiFiFlow dashboard/portal login passwords (`public.users.password_hash`, hashed with Argon2id). **Never reuse application login passwords as RADIUS network credentials.**
- **Zero Secret Leakage:** Network passwords and RADIUS NAS shared secrets are never returned through API responses, application logs, or `audit.audit_logs`.

---

## 2. Dedicated `wiflow_radius` Role Provisioning (Staging & Production)

Before starting FreeRADIUS in staging or production, provision the dedicated PostgreSQL role using [init-radius-role.sql](file:///home/benson/Documents/Wifi/wiflow/infrastructure/freeradius/init-radius-role.sql):

1. Generate a unique, high-entropy password for `wiflow_radius` (see Section 3) and store it in your secrets manager as `RADIUS_DB_PASSWORD`.
2. Replace the placeholder password in a temporary, non-committed copy (or pass via `psql -v`) and run as a PostgreSQL superuser after Alembic migrations have applied through `0007`:
   ```bash
   sudo -u postgres psql -d wiflow -f infrastructure/freeradius/init-radius-role.sql
   ```
3. Verify least-privilege role attributes and ownership boundaries:
   ```sql
   SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls
   FROM pg_roles WHERE rolname = 'wiflow_radius';
   -- Expected: rolsuper=f, rolcreatedb=f, rolcreaterole=f, rolbypassrls=f
   ```
4. Confirm `wiflow_radius`:
   - Does **not** own the database, the `radius` schema, or any tables.
   - Has **zero privileges** on `public`, `network`, and `audit` schemas.
   - Has `SELECT` only on `radius.nas`, `radcheck`, `radreply`, `radgroupcheck`, `radgroupreply`, `radusergroup`; `SELECT, INSERT, UPDATE` on `radius.radacct`; `SELECT, INSERT` on `radius.radpostauth`.

---

## 3. Secret Generation, Storage, Rotation & Recovery

**Never use committed or placeholder credentials in staging or production.**

### 3.1 Generation
Generate separate secrets for `RADIUS_DB_PASSWORD` and each router's `RADIUS_NAS_SECRET`:
```bash
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 3.2 Storage
- `RADIUS_DB_PASSWORD`: Inject into the FreeRADIUS runtime from your secrets manager (never in Git, `.env.example`, or Docker images).
- `RADIUS_NAS_SECRET`: Authoritative copy stored encrypted (AES-256-GCM) in `network.router_credentials` and synchronized into `radius.nas` via `POST /api/v1/radius/routers/{router_id}/sync-nas`.

### 3.3 Rotation
- **Database role password (`wiflow_radius`)**: Update in PostgreSQL (`ALTER ROLE wiflow_radius WITH PASSWORD '...'`), update secrets manager, and restart FreeRADIUS with zero-downtime rolling reload.
- **NAS shared secret (`RADIUS_NAS_SECRET`)**: Rotate via `POST /api/v1/routers/{router_id}/credentials/rotate`, sync via `POST /api/v1/radius/routers/{router_id}/sync-nas`, update `/radius` secret on the MikroTik router, and reload FreeRADIUS clients during a maintenance window.

### 3.4 Recovery
- If `RADIUS_DB_PASSWORD` is lost, rotate it via PostgreSQL superuser and redeploy FreeRADIUS config.
- If a NAS shared secret is out of sync between MikroTik and `radius.nas`, rotate and re-sync both sides; verify via `radtest` before restoring traffic.

---

## 4. MikroTik Rate-Limit Direction Semantics

WiFiFlow formats `Mikrotik-Rate-Limit` as:
```text
{upload_kbps}k/{download_kbps}k
```
From MikroTik's router interface perspective:
- `rx-rate` (first value) = **client upload** (`upload_kbps`)
- `tx-rate` (second value) = **client download** (`download_kbps`)

---

## 5. Mandatory Controlled-Lab Verification Procedure (UDP 1812 & 1813)

Execute all 7 checks in a controlled FreeRADIUS 3.2.x + MikroTik RouterOS v7 lab over a private management/VPN network before declaring production readiness:

1. **Access-Request / Access-Accept & Access-Reject (UDP 1812)**:
   - Run `radtest <username> <network_password> <freeradius_ip> 0 <nas_secret>` for an active synced account; verify `Access-Accept` with `Mikrotik-Rate-Limit`, `Session-Timeout`, and `Simultaneous-Use`, plus a row in `radius.radpostauth`.
   - Test wrong password, suspended account (`Auth-Type := Reject`), and past `Expiration`; verify `Access-Reject`.
2. **Hotspot & PPPoE Authentication**:
   - Authenticate a real client through MikroTik Hotspot (CHAP/PAP) and a PPPoE client (CHAP/MS-CHAPv2); verify IP assignment and active session creation.
3. **Accounting Start, Interim-Update & Stop (UDP 1813)**:
   - Configure MikroTik `interim-update=1m` and verify `Start`, `Interim-Update`, and `Stop` packets populate `radius.radacct`, `network.network_sessions`, and `network.usage_aggregates`.
4. **Duplicate & Out-of-Order Accounting**:
   - Replay a captured `Start`, `Interim-Update`, and `Stop` packet via `radclient -x <ip>:1813 acct <nas_secret>`; verify zero duplicate `network_sessions` rows, zero double-counted octets in `usage_aggregates`, and that a late `Interim-Update` after `Stop` does not reopen the session or decrease counters.
   - Verify 64-bit gigaword rollover (`Acct-Input-Gigawords` / `Acct-Output-Gigawords`) reconciles accurately.
5. **NAS Shared-Secret Validation & Tenant Isolation**:
   - Send `Access-Request` with an incorrect NAS shared secret and from an unregistered NAS IP; verify packet is dropped/rejected.
   - Confirm Tenant B's NAS cannot authenticate Tenant A's subscriber.
6. **MikroTik Rate-Limit Direction**:
   - Configure an asymmetric profile (e.g., `upload_kbps=2000`, `download_kbps=10000` → `2000k/10000k`), run a client speed test, and verify client upload caps near 2 Mbps and client download caps near 10 Mbps.
7. **Session Termination & Usage Reconciliation**:
   - Disconnect the client cleanly (and via `Session-Timeout` expiry), confirm `Stop` packet sets `network_sessions.status = 'CLOSED'` with `termination_cause`, and reconcile `SUM(acctinputoctets/acctoutputoctets)` in `radius.radacct` against `network.usage_aggregates`.
