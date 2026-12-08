# WiFlow Remote Testing Setup (Single HTTPS Entry Point via Nginx + ngrok)

This overlay exposes only WiFlow's web applications and HTTP API through **one public HTTPS entry point** (`ngrok` → containerized Nginx `remote-proxy` on `127.0.0.1:8080`) without modifying the accepted baseline `docker-compose.yml` or exposing PostgreSQL, Redis, or FreeRADIUS.

## 1. Public vs. Private Service Exposure

| Service | Public via ngrok? | Local Binding | Route / Notes |
|---|---|---|---|
| Marketing website (`@wiflow/marketing`) | **Yes** | `127.0.0.1:3002` | `https://<ngrok-domain>/` |
| Captive portal (`@wiflow/captive-portal`) | **Yes** | `127.0.0.1:3001` | `https://<ngrok-domain>/portal/p/<tenant-slug>` |
| ISP dashboard (`@wiflow/isp-dashboard`) | **Yes (authenticated)** | `127.0.0.1:3000` | `https://<ngrok-domain>/app/login` |
| Backend API (FastAPI) | **Yes (app-authenticated)** | `127.0.0.1:8000` | `https://<ngrok-domain>/api/v1/*` (`/docs`, `/redoc`, `/openapi.json` blocked with `404`) |
| Payment callbacks (M-Pesa / Pesapal) | **Yes (callback-secret verified)** | `127.0.0.1:8000` | `/api/v1/payments/callbacks/{mpesa,pesapal}/{gateway_id}/{secret}` — bypasses dashboard auth; secret redacted in Nginx logs; `32k` max body & `30r/s` rate limit |
| PostgreSQL (`5432`) | **No** | `127.0.0.1:5432` | Private loopback only |
| Redis (`6379`) | **No** | `127.0.0.1:6379` | Private loopback only |
| FreeRADIUS (`1812/1813 UDP`) | **No** | `127.0.0.1:1812-1813/udp` | Private loopback only |

## 2. Quick Start

1. **Determine your ngrok HTTPS URL** (static domain from your ngrok dashboard, or start `ngrok http 127.0.0.1:8080` first to obtain the assigned `https://*.ngrok-free.app` URL).
2. **Create the Git-ignored remote env file:**
   ```bash
   cp infrastructure/remote-testing/.env.remote.example infrastructure/remote-testing/.env.remote
   ```
   Edit `infrastructure/remote-testing/.env.remote` and set `REMOTE_PUBLIC_URL=https://<your-ngrok-domain>` (no trailing slash).
3. **Start the hardened remote-testing stack:**
   ```bash
   ./infrastructure/remote-testing/start-remote-test.sh
   ```
4. **Start ngrok (if not already running):**
   ```bash
   ngrok http 127.0.0.1:8080
   # Or with a reserved static domain:
   ngrok http --url=<your-static-domain> 127.0.0.1:8080
   ```
5. **Share tester URLs (synthetic test data only):**
   - Marketing site: `https://<your-ngrok-domain>/`
   - Captive portal: `https://<your-ngrok-domain>/portal/p/<tenant-slug>`
   - ISP dashboard: `https://<your-ngrok-domain>/app/login`

## 3. Teardown (Always Run When Testing Ends)

1. Stop the `ngrok` tunnel (`Ctrl+C` in the ngrok terminal).
2. Stop the Docker stack:
   ```bash
   ./infrastructure/remote-testing/stop-remote-test.sh
   ```

## 4. Security Requirements

- **Synthetic data only:** ngrok terminates TLS at its edge by default; never enter real subscriber PII, real payment credentials, or production secrets.
- **Production payment gates stay disabled:** `PESAPAL_PRODUCTION_SAAS_APPROVAL_GRANTED=false` and `APP_ENV=development` are pinned in `docker-compose.remote.yml`.
- **Same-origin HTTPS cookies:** Because all web apps and `/api/v1/*` share one HTTPS origin, `COOKIE_SECURE=true` and `COOKIE_SAMESITE=lax` work natively without cross-site cookie issues.
- **Callback secret protection:** Safaricom Daraja and Pesapal callback paths are reachable without dashboard login authentication; FastAPI validates the per-gateway callback secret and Nginx redacts the secret segment in all access logs.
- **Optional extra dashboard gate:** If you want an additional layer in front of `/app` beyond WiFlow's login, apply an ngrok Traffic Policy or Nginx `auth_basic` on `/app/` only — never on `/api/v1/payments/callbacks/`.
- **Limitation without physical MikroTik:** Remote testing validates the portal, dashboard, API, and sandbox payment flows, but does not prove physical Wi-Fi association, RouterOS integration, or internet access through a router.
