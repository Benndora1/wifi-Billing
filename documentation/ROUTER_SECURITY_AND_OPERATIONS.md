# Router Security & Pre-Production Operations Guide

**Milestone:** 6 — Network & Router Management  
**Status:** Production-readiness gate documentation

---

## 1. Encryption Key Policy (`CREDENTIAL_ENCRYPTION_KEY`)

WiFiFlow encrypts `network.router_credentials` (`ROUTER_API` passwords and `RADIUS_NAS_SECRET` shared secrets) using **AES-256-GCM (AEAD)** with Associated Authenticated Data (`tenant_id:router_id:credential_type:key_version`).

> **PROHIBITION:** **Do NOT store real router credentials or production RADIUS shared secrets while the placeholder development key (`AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=`) remains configured.** Any environment using the placeholder key must be treated as untrusted local development only.

### 1.1 Key Generation
Generate a unique 256-bit (32-byte) URL-safe base64 key per environment:

```bash
python3 -c "import os, base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode('ascii'))"
```

### 1.2 Storage & Configuration
- Store `CREDENTIAL_ENCRYPTION_KEY` in a dedicated secrets manager (e.g., Vault, AWS Secrets Manager, GCP Secret Manager, or encrypted Kubernetes/systemd secrets) injected via environment variables at runtime.
- **Never** commit `CREDENTIAL_ENCRYPTION_KEY` to Git, `.env.example`, container images, or store it in the PostgreSQL database.
- Set `CREDENTIAL_KEY_VERSION` (`1`, `2`, ...) to match the active key version.

### 1.3 Backup & Recovery
- Maintain an encrypted, access-controlled, offline backup of every active and historical `CREDENTIAL_ENCRYPTION_KEY` indexed by `key_version`.
- **Loss of `CREDENTIAL_ENCRYPTION_KEY` makes existing `network.router_credentials` permanently unrecoverable.** If a key is lost, operators must rotate credentials directly on affected routers and re-register them via `POST /api/v1/routers/{router_id}/credentials/rotate`.
- Test key recovery during scheduled PostgreSQL backup/restore drills.

### 1.4 Key Rotation Procedure
1. Provision a new key under `CREDENTIAL_KEY_VERSION = N+1` while keeping version `N` available to the rotation worker/script.
2. Re-encrypt active `network.router_credentials` rows using `key_version = N+1` (fresh 96-bit nonces and updated AAD).
3. Verify decryption against `N+1` on a staging clone, then retire key version `N` after retention windows expire.

---

## 2. Mandatory Pre-Production Live MikroTik RouterOS v7 Integration Gate

Milestone 6 automated tests verify the adapter contract, unreachable/refused socket handling, AEAD encryption, credential rotation, and tenant isolation. **Before production rollout**, the following live lab tests against supported **MikroTik RouterOS v7** hardware (or CHR lab) over **API-SSL (`8729/tcp`)** are mandatory:

1. **Private Management Path**: Confirm RouterOS API-SSL (`8729/tcp`) is reachable only over a private management network or VPN (never exposed to the public internet).
2. **Least-Privilege Router Account**: Create a dedicated read-only RouterOS user/group (`read`, `api` policies only — no `write`, `ftp`, `reboot`, or `policy` permissions).
3. **Live Handshake & TLS Verification**: Run `POST /api/v1/routers/{router_id}/health-check` against the lab router and verify:
   - RouterOS v7 `/login` succeeds over API-SSL.
   - `/system/identity/print` matches `routers.identity_name` (`status = ONLINE`, `last_seen_at` updated).
   - `/system/resource/print` populates `routeros_version`, `cpu_load_pct`, and `memory_used_pct`.
4. **Identity Mismatch**: Change the router's `/system identity` in the lab and verify health check transitions router status to `DEGRADED` with an explicit mismatch error.
5. **Timeout & Unreachable Resilience**: Block API-SSL on the lab firewall and verify health check returns within `ROUTER_HEALTHCHECK_TIMEOUT_SECONDS`, marks the router `OFFLINE`, and leaks zero secrets in API responses or logs.

---

## 3. Deferred ISP Dashboard UI (Tracked Follow-Up)

The verified Milestone 6 REST APIs (`POST/GET /api/v1/routers`, `POST /api/v1/routers/{id}/credentials/rotate`, `POST /api/v1/routers/{id}/health-check`, `GET /api/v1/routers/{id}/health-metrics`) are ready. The corresponding **ISP Dashboard frontend screens** (router registration form, site selector, credential rotation dialog, and live health status/history table) are intentionally deferred so Milestone 6 stayed focused on encryption, adapter boundaries, and RLS security, and can be added in a dedicated UI pass without changing the backend contract.
