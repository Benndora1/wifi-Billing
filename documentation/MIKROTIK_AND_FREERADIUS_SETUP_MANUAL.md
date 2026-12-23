# WiFlow Operator Manual: MikroTik RouterOS v7 & FreeRADIUS Setup

**Audience:** ISP operators and engineers setting up MikroTik + FreeRADIUS with WiFlow for the first time.  
**Related Technical References:**
- `documentation/FREERADIUS_SECURITY_AND_OPERATIONS.md`
- `documentation/MIKROTIK_CAPTIVE_PORTAL_HANDOFF.md`
- `documentation/ROUTER_SECURITY_AND_OPERATIONS.md`
- `documentation/PESAPAL_CAPTIVE_PORTAL_WALLED_GARDEN.md`

---

## 1. How Everything Fits Together (The Big Picture)

You do **not** install FreeRADIUS manually from scratch — WiFlow already includes a pre-configured, multi-tenant **FreeRADIUS 3.2** Docker container connected to PostgreSQL.

Here is how a Wi-Fi customer gets online:

```text
  Customer Phone (Wi-Fi)
         │
         │ 1. Joins Wi-Fi → redirected to WiFlow Captive Portal (HTTPS)
         ▼
  MikroTik Router (e.g. 10.10.0.2 over WireGuard VPN)
         │
         ├──► UDP 1812 (Auth)       ──► WiFlow FreeRADIUS (10.10.0.1) ──► PostgreSQL (radius.*)
         ├──► UDP 1813 (Accounting) ──► WiFlow FreeRADIUS (10.10.0.1) ──► radius.radacct → Celery → WiFlow UI
         └──◄ UDP 3799 (CoA / Kick) ◄── WiFlow Backend / Celery Worker (when subscription expires)
```

### What each port does

| Protocol & Port | Direction | Purpose | Public Internet? |
|---|---|---|---|
| **UDP 1812** | MikroTik → FreeRADIUS | **Authentication** — checks username/password and returns speed limit (`Mikrotik-Rate-Limit`) & expiry (`Session-Timeout`) | **NEVER** (private VPN / LAN only) |
| **UDP 1813** | MikroTik → FreeRADIUS | **Accounting** — reports session start, data usage (MB/GB), and session stop | **NEVER** (private VPN / LAN only) |
| **UDP 3799** | WiFlow → MikroTik | **CoA / Disconnect** — kicks a user offline immediately when their package expires or is suspended | **NEVER** (private VPN / LAN only) |
| **TCP 443 / 8729** | WiFlow → MikroTik | **Router Health / Management API** — optional router health polling from WiFlow | **NEVER** (private VPN / LAN only) |
| **HTTPS 443** | Phone → WiFlow | **Captive Portal & Payments** — customer buys a package via M-Pesa / Pesapal / Voucher | **Yes** (public HTTPS) |

> **Golden Security Rule:** Never expose FreeRADIUS (`1812/1813`), CoA (`3799`), MikroTik WinBox/API, PostgreSQL (`5432`), or Redis (`6379`) to the public internet. Always connect MikroTik to your WiFlow server over a **private LAN** or a **WireGuard VPN**.

---

## 2. Example Network Plan (Used Throughout This Manual)

If your WiFlow server and MikroTik router are in different locations, connect them with WireGuard (see Part 2). If they are on the same local office/lab LAN, substitute your actual LAN IPs.

| Device | Private Management IP | Notes |
|---|---|---|
| **WiFlow Server (Ubuntu + Docker)** | `10.10.0.1` | Hosts FreeRADIUS, Backend API, PostgreSQL, Redis, Celery |
| **MikroTik Router (RouterOS v7)** | `10.10.0.2` | Hotspot gateway for Wi-Fi subscribers |
| **Management Subnet (CIDR)** | `10.10.0.0/24` | Allowed range for `COA_ALLOWED_MANAGEMENT_CIDRS` |
| **RADIUS Shared Secret** | *(generate 24+ random chars)* | Must match in **both** WiFlow Dashboard and MikroTik |

---

## 3. Part 1 — Setting Up FreeRADIUS in WiFlow

WiFlow's FreeRADIUS container (`infrastructure/docker/freeradius.Dockerfile`) is already wired to PostgreSQL using a least-privilege database role (`wiflow_radius`) that can only read/write the `radius.*` schema.

### Step 1.1: Configure `.env` on the WiFlow server

Open `.env` in your WiFlow repository root and set:

```dotenv
# Bind FreeRADIUS ONLY to your private VPN or LAN interface IP (never 0.0.0.0 on a public VPS!)
# Use 127.0.0.1 for local-only testing, or 10.10.0.1 for your WireGuard/LAN IP.
FREERADIUS_BIND_HOST=10.10.0.1

# Strong password for the least-privilege FreeRADIUS SQL role
FREERADIUS_DB_PASSWORD=replace-with-a-strong-random-password

# Allow WiFlow to send CoA Disconnect (UDP 3799) ONLY to your private router subnet
COA_REQUIRE_ALLOWLIST=true
COA_ALLOWED_MANAGEMENT_CIDRS=10.10.0.0/24
```

### Step 1.2: Start the WiFlow Docker stack

```bash
docker compose up -d --build
```

Verify FreeRADIUS is **healthy**:

```bash
docker compose ps freeradius
docker logs --tail 30 wiflow-freeradius-1
```

You should see `Ready to process requests` in the logs and status `(healthy)` (the healthcheck verifies `radiusd` is running and listening on UDP `1812` and `1813`).

### Step 1.3: Confirm the Ubuntu firewall allows RADIUS only from your private VPN/LAN

```bash
# Example using ufw (replace wg0 with your WireGuard or private LAN interface)
sudo ufw allow in on wg0 to any port 1812 proto udp
sudo ufw allow in on wg0 to any port 1813 proto udp
```

Never open UDP `1812` or `1813` on your public `eth0` / internet interface.

---

## 4. Part 2 — Private VPN Tunnel Between MikroTik & WiFlow (WireGuard)

*(Skip Part 2 if your MikroTik and WiFlow server are already on the same private LAN.)*

### Step 2.1: On the Ubuntu WiFlow server

1. Install WireGuard and generate a keypair:
   ```bash
   sudo apt update && sudo apt install -y wireguard
   wg genkey | tee /tmp/server_priv.key | wg pubkey > /tmp/server_pub.key
   cat /tmp/server_pub.key   # Copy this for MikroTik
   ```
2. Create `/etc/wireguard/wg0.conf` (after getting the MikroTik public key in Step 2.2):
   ```ini
   [Interface]
   Address = 10.10.0.1/24
   ListenPort = 51820
   PrivateKey = <SERVER_PRIVATE_KEY>

   [Peer]
   # MikroTik Router 1
   PublicKey = <MIKROTIK_PUBLIC_KEY>
   AllowedIPs = 10.10.0.2/32
   ```
3. Enable WireGuard and allow UDP `51820`:
   ```bash
   sudo ufw allow 51820/udp
   sudo systemctl enable --now wg-quick@wg0
   rm -f /tmp/server_priv.key /tmp/server_pub.key
   ```

### Step 2.2: On the MikroTik Router (RouterOS v7 Terminal)

Open **WinBox → New Terminal** (or SSH into the router) and run:

```routeros
# 1. Create WireGuard interface (RouterOS generates its own keypair automatically)
/interface wireguard
add name=wg-wiflow listen-port=51820

# Print the router's public key and copy it to the Ubuntu server's [Peer] block
/interface wireguard print

# 2. Assign the router's VPN IP
/ip address
add address=10.10.0.2/24 interface=wg-wiflow

# 3. Add the WiFlow server as a peer (replace <SERVER_PUBLIC_IP> and <SERVER_PUBLIC_KEY>)
/interface wireguard peers
add interface=wg-wiflow \
    public-key="<SERVER_PUBLIC_KEY>" \
    endpoint-address=<SERVER_PUBLIC_IP> \
    endpoint-port=51820 \
    allowed-address=10.10.0.1/32 \
    persistent-keepalive=25s
```

### Step 2.3: Test the tunnel

From the MikroTik terminal:

```routeros
/ping 10.10.0.1 count=4
```

You must see `0% packet loss` before continuing.

---

## 5. Part 3 — Register the MikroTik Router in WiFlow Dashboard

Before MikroTik can talk to FreeRADIUS, WiFlow must know the router's IP and shared secret so FreeRADIUS trusts it in `radius.nas`.

1. Log into the **WiFlow ISP Dashboard** (`/dashboard/network`).
2. Create a **Network Site** (if you don't have one yet), e.g. `Main Tower`.
3. Click **Register Router** and fill in:
   - **Router name:** `Main-CCR-01`
   - **NAS identifier:** `nas-main-01` *(must match `/system identity` or RADIUS NAS-Identifier on MikroTik)*
   - **Management host:** `10.10.0.2`
   - **NAS IP address:** `10.10.0.2` *(the exact IP FreeRADIUS will see packets coming from)*
   - **CoA port:** `3799`
   - **Vendor:** `MIKROTIK`
   - **API username:** `wiflow-api` *(dedicated MikroTik user created in Step 6.1)*
   - **API password:** *(strong password matching Step 6.1)*
   - **RADIUS shared secret:** *(strong 24+ character secret — save this for Step 6.2)*
4. Click **Inspect** on the newly registered router, then click **Sync FreeRADIUS NAS**.
   - This inserts/updates the router in PostgreSQL's `radius.nas` table.
5. **Important — Reload FreeRADIUS so it loads the new NAS client:**
   FreeRADIUS reads `radius.nas` on startup (`read_clients = yes`), so whenever you add a new router or rotate its RADIUS secret, restart the FreeRADIUS container:
   ```bash
   docker compose restart freeradius
   ```

---

## 6. Part 4 — Configure MikroTik RouterOS v7

Run these commands in **WinBox → New Terminal** (replace placeholders like `<RADIUS_SHARED_SECRET>`, `<PORTAL_DOMAIN>`, and `<TENANT_SLUG>`).

### Step 6.1: Create a dedicated MikroTik API user (for WiFlow health checks)

Never give WiFlow the router's full `admin` account.

```routeros
/user group
add name=wiflow-readonly policy=api,read,test

/user
add name=wiflow-api group=wiflow-readonly password="<STRONG_API_PASSWORD>" address=10.10.0.1/32
```

### Step 6.2: Point MikroTik RADIUS to WiFlow FreeRADIUS

```routeros
/radius
add service=hotspot,ppp \
    address=10.10.0.1 \
    src-address=10.10.0.2 \
    secret="<RADIUS_SHARED_SECRET>" \
    authentication-port=1812 \
    accounting-port=1813 \
    timeout=3000ms \
    comment="WiFlow FreeRADIUS"
```

### Step 6.3: Enable CoA / Disconnect (UDP 3799)

This lets WiFlow immediately disconnect a subscriber when their package expires or is suspended.

```routeros
/radius incoming
set accept=yes port=3799

# Restrict UDP 3799 ONLY to the WiFlow server over the private VPN/LAN
/ip firewall filter
add chain=input protocol=udp dst-port=3799 src-address=10.10.0.1 in-interface=wg-wiflow action=accept comment="Allow WiFlow CoA/Disconnect"
```

### Step 6.4: Configure the Hotspot Server & Profile

If you haven't created a Hotspot yet, run the WinBox wizard (**IP → Hotspot → Hotspot Setup**) on your Wi-Fi bridge interface (e.g. `bridge-hotspot`, subnet `192.168.88.0/24`), then apply WiFlow's RADIUS settings to the Hotspot Server Profile:

```routeros
# List your hotspot profiles to find the name (commonly hsprof1)
/ip hotspot profile print

# Enable RADIUS authentication, accounting, and PAP handoff
/ip hotspot profile
set hsprof1 \
    use-radius=yes \
    radius-accounting=yes \
    radius-interim-update=5m \
    login-by=http-chap,http-pap \
    html-directory=hotspot
```

> **Why `http-pap`?** WiFlow issues one-time credentials (`Cleartext-Password`) that the captive portal POSTs directly to the router's local `$(link-login-only)` endpoint. Enabling `http-pap` alongside `http-chap` ensures seamless login handoff.

### Step 6.5: Configure the Walled Garden (Allow Portal Before Login)

Unauthenticated Wi-Fi users have no internet access yet, so MikroTik must allow traffic to your WiFlow captive portal and API domains:

```routeros
/ip hotspot walled-garden
add dst-host=<YOUR_PORTAL_DOMAIN> action=allow comment="WiFlow Captive Portal"
add dst-host=<YOUR_API_DOMAIN> action=allow comment="WiFlow Backend API"

# Only if you also enable Pesapal checkout on the captive portal:
# add dst-host=cybqa.pesapal.com action=allow comment="Pesapal Sandbox"
# add dst-host=pay.pesapal.com action=allow comment="Pesapal Production"
```

*(If your captive portal and API share the same domain, e.g. `wifi.yourisp.com`, add that single hostname.)*

### Step 6.6: Upload the External Captive Portal `hotspot/login.html`

On your computer, save the following file as `login.html` (replacing `<YOUR_PORTAL_BASE_URL>` and `<YOUR_TENANT_SLUG>`, e.g. `https://wifi.yourisp.com/portal/p/demo-isp`):

```html
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>Redirecting to Wi-Fi Portal...</title>
</head>
<body>
  <form name="redirect" action="https://<YOUR_PORTAL_BASE_URL>/p/<YOUR_TENANT_SLUG>" method="get">
    <input type="hidden" name="link-login-only" value="$(link-login-only)">
    <input type="hidden" name="mac" value="$(mac)">
    <input type="hidden" name="ip" value="$(ip)">
    <input type="hidden" name="dst" value="$(link-orig)">
    <input type="hidden" name="error" value="$(error)">
    <noscript><button type="submit">Continue to Wi-Fi Login</button></noscript>
  </form>
  <script>document.redirect.submit();</script>
</body>
</html>
```

Upload `login.html` into the router's **`hotspot/`** directory (or `flash/hotspot/` on routers with flash storage) via **WinBox → Files** (drag and drop to replace the default `hotspot/login.html`).

---

## 7. Part 5 — Testing & Verification Checklist

Run these checks in order. Do not skip straight to live customers until every check passes.

### Check 1: Test FreeRADIUS locally on the WiFlow server (no router needed)

Watch FreeRADIUS logs in one terminal:

```bash
docker logs -f wiflow-freeradius-1
```

In a second terminal, test an active subscriber created in WiFlow:

```bash
docker exec wiflow-backend-1 radtest <SUBSCRIBER_USERNAME> <SUBSCRIBER_PASSWORD> 127.0.0.1 0 <RADIUS_SHARED_SECRET>
```

Expected: `Received Access-Accept` with `Mikrotik-Rate-Limit = "<upload>k/<download>k"`.

### Check 2: Test RADIUS from MikroTik

1. Join the MikroTik Hotspot Wi-Fi on a phone.
2. Confirm the phone automatically opens your WiFlow Captive Portal with `link-login-only`, `mac`, and `ip` in the URL.
3. Redeem a test **Voucher** (or complete a **Sandbox M-Pesa** payment).
4. Confirm the portal shows **Access Ready** and logs the phone into the Hotspot automatically.
5. On MikroTik, verify the active session and RADIUS counters:
   ```routeros
   /ip hotspot active print
   /radius monitor 0 once
   /queue simple print
   ```
   You should see:
   - `accepts` incrementing on `/radius monitor 0 once`.
   - The user listed in `/ip hotspot active print`.
   - A dynamic speed-limit queue matching the package's `Mikrotik-Rate-Limit` in `/queue simple print`.

### Check 3: Verify Accounting & Expiry CoA Disconnect

1. Wait for an accounting packet (or disconnect/reconnect the phone), then trigger the accounting sync in WiFlow (or enable `CELERY_SCHEDULE_M19_RADACCT_BRIDGE_ENABLED=true`) and confirm the session appears in **ISP Dashboard → Network → Sessions**.
2. Suspend or expire the test subscription in WiFlow and run **Sweep Due** in **ISP Dashboard → Subscriptions**.
3. Confirm the phone is immediately disconnected from MikroTik (`/ip hotspot active print` no longer shows the session) and re-login returns `Access-Reject`.

---

## 8. Part 6 — Troubleshooting Quick Reference

| Symptom | Most Likely Cause | Fix |
|---|---|---|
| MikroTik `/radius monitor` shows `timeouts` and `wiflow-freeradius-1` logs `Ignoring request from unknown client` | Router IP not in `radius.nas`, wrong `src-address`, or FreeRADIUS was not restarted after **Sync FreeRADIUS NAS** | Verify **NAS IP address** in WiFlow matches MikroTik's `src-address` (`10.10.0.2`), click **Sync FreeRADIUS NAS**, then run `docker compose restart freeradius`. |
| FreeRADIUS logs `Access-Reject` for a valid subscriber | Subscription is not `ACTIVE`, password mismatch, or `http-pap` disabled on Hotspot profile | Check subscription status in WiFlow (**Subscriptions → Process Outbox** if newly paid) and confirm `login-by=http-chap,http-pap` on `/ip hotspot profile`. |
| Phone connects to Wi-Fi but captive portal page won't load | Portal or API hostname missing from MikroTik Walled Garden, or DNS blocked | Add both portal and API domains in `/ip hotspot walled-garden` and verify the Hotspot DHCP hands out working DNS servers. |
| Portal loads and payment succeeds, but **"Connect to Wi-Fi"** fails | `link-login-only` is not a private/allowlisted IP | Ensure the MikroTik hotspot gateway uses a private RFC 1918 IP (e.g. `192.168.88.1`) or add its hostname to `NEXT_PUBLIC_ALLOWED_HOTSPOT_HOSTS`. |
| Subscription expires in WiFlow, but user stays online on MikroTik | CoA Disconnect (`UDP 3799`) blocked by `COA_ALLOWED_MANAGEMENT_CIDRS` or MikroTik firewall | Confirm `COA_ALLOWED_MANAGEMENT_CIDRS` includes `10.10.0.0/24`, `/radius incoming set accept=yes port=3799` is set, and firewall allows UDP `3799` from `10.10.0.1`. |
| Speed limit is not enforced | `Mikrotik-Rate-Limit` not returned or FastTrack bypassing Hotspot queues | Verify `radtest` shows `Mikrotik-Rate-Limit` in `Access-Accept` and disable/exclude Hotspot subnet from RouterOS `fasttrack-connection` firewall rule. |
