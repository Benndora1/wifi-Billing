#!/usr/bin/env bash
# =============================================================================
# WiFiFlow M19.5 — Isolated Full-Stack Docker Staging Integration Rehearsal
# =============================================================================
# Brings up an isolated 6-service staging environment (`postgres`, `redis`,
# `migrate`, `backend`, `celery-worker`, `celery-beat`, `freeradius`) using
# dedicated staging ports and volumes, runs Scenarios A–F live across HTTP API,
# PostgreSQL FORCE RLS, Redis/Celery workers, and FreeRADIUS UDP 1812/1813,
# and tears down ONLY M19.5 resources on exit.
#
# ZERO live Pesapal / Safaricom Daraja calls; ZERO physical MikroTik connections.
# =============================================================================
set -euo pipefail

PROJECT="wiflow-m195-staging"
NET="${PROJECT}_default"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

export POSTGRES_PORT="${M195_POSTGRES_PORT:-55436}"
export REDIS_PORT="${M195_REDIS_PORT:-56381}"
export BACKEND_PORT="${M195_BACKEND_PORT:-18002}"
export FREERADIUS_BIND_HOST="127.0.0.1"
export FREERADIUS_DB_PASSWORD="change_me_radius_sql_password"
export POSTGRES_APP_PASSWORD="change_me_app_runtime_password"
export POSTGRES_WORKER_PASSWORD="change_me_worker_runtime_password"
export CELERY_BEAT_ENABLED="false"

cleanup() {
  echo "=== CLEANUP M19.5 STAGING REHEARSAL ==="
  docker rm -f "${PROJECT}-nas-a" "${PROJECT}-nas-b" >/dev/null 2>&1 || true
  docker compose -p "$PROJECT" --profile scheduler down -v --remove-orphans >/dev/null 2>&1 || true
  echo "M195_CLEANUP_COMPLETE"
}
trap cleanup EXIT

echo "=== 1. START ISOLATED 6-SERVICE STAGING STACK ==="
docker compose -p "$PROJECT" --profile scheduler up -d postgres redis backend celery-worker celery-beat freeradius

echo "=== 2. WAIT FOR ALL 6 SERVICES TO REPORT HEALTHY ==="
for _ in $(seq 1 40); do
  all_ok=true
  summary=""
  for svc in postgres redis backend celery-worker celery-beat freeradius; do
    st=$(docker inspect -f '{{.State.Health.Status}}' "${PROJECT}-${svc}-1" 2>/dev/null || echo "missing")
    summary="${summary} ${svc}=${st}"
    if [ "$st" != "healthy" ]; then
      all_ok=false
    fi
  done
  if [ "$all_ok" = true ]; then
    echo "M195_ALL_6_SERVICES_HEALTHY:${summary}"
    break
  fi
  sleep 2
done
if [ "$all_ok" != true ]; then
  echo "FAILED_HEALTH:${summary}"
  exit 1
fi

echo "=== 3. START 2 ISOLATED LAB NAS CONTAINERS FOR MULTI-TENANT RADIUS ==="
docker run -d --name "${PROJECT}-nas-a" --network "$NET" "${PROJECT}-backend:latest" sleep 300 >/dev/null
docker run -d --name "${PROJECT}-nas-b" --network "$NET" "${PROJECT}-backend:latest" sleep 300 >/dev/null
IP_A=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${PROJECT}-nas-a")
IP_B=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${PROJECT}-nas-b")

echo "=== 4. ONBOARD 2 TENANTS VIA LIVE HTTP API, PROVISION SUBSCRIBERS, VERIFY ISOLATION ==="
docker exec -i \
  -e IP_A="$IP_A" \
  -e IP_B="$IP_B" \
  -e ADMIN_DB_URL="postgresql+psycopg://wiflow:change_me_in_local_env@postgres:5432/wiflow" \
  "${PROJECT}-backend-1" python - <<'PY'
import os
from uuid import UUID
import httpx
from app.db.session import create_db_engine, create_session_factory
from app.modules.identity.models import User
from app.modules.identity.security import hash_password

admin_e = create_db_engine(os.environ["ADMIN_DB_URL"], pool_size=2, max_overflow=0)
admin_sf = create_session_factory(admin_e)
ip_a = os.environ["IP_A"]
ip_b = os.environ["IP_B"]
password = "StagingPassword#2026"

with admin_sf() as s, s.begin():
    u = User(email="m195-live-admin@example.com", full_name="M19.5 Admin", password_hash=hash_password(password), is_active=True, is_platform_admin=True)
    s.add(u); s.flush(); admin_id = u.id

base_url = "http://127.0.0.1:8000/api/v1"
client = httpx.Client(base_url=base_url, timeout=15.0)
assert client.get("/health/ready").status_code == 200

tok = client.post("/auth/token", json={"email": "m195-live-admin@example.com", "password": password}).json()["access_token"]
ahdr = {"Authorization": f"Bearer {tok}"}

plan_code = "m195-live-plan"
assert client.post("/platform/saas-plans", headers=ahdr, json={"code": plan_code, "name": "M19.5 Live Plan", "monthly_price": "2500.00", "currency_code": "KES", "max_routers": 20, "max_active_subscribers": 1000}).status_code == 201

def setup_isp(slug, nas_ip, up_kbps, down_kbps):
    owner_email = f"owner-{slug}@example.com"
    t = client.post("/platform/tenants", headers=ahdr, json={"name": f"ISP {slug}", "slug": slug, "owner_email": owner_email, "owner_full_name": f"Owner {slug}", "owner_password": password, "saas_plan_code": plan_code}).json()
    tid = UUID(t["tenant"]["id"])
    otok = client.post("/auth/token", json={"email": owner_email, "password": password}).json()["access_token"]
    hdr = {"Authorization": f"Bearer {otok}"}
    site_id = client.post("/network-sites", headers=hdr, json={"name": f"Site {slug}", "code": f"S-{slug}"}).json()["id"]
    router_id = client.post("/routers", headers=hdr, json={"site_id": site_id, "name": f"R-{slug}", "nas_identifier": f"nas-{slug}", "management_host": nas_ip, "nas_ip_address": nas_ip, "coa_port": 3799, "vendor": "MIKROTIK", "api_username": f"api-{slug}", "api_password": f"ApiPass#{slug}2026", "radius_shared_secret": f"sec-{slug}-12345"}).json()["id"]
    assert client.post(f"/radius/routers/{router_id}/sync-nas", headers=hdr).status_code == 200
    bw_id = client.post("/bandwidth-profiles", headers=hdr, json={"name": f"BW {slug}", "code": f"BW-{slug}", "upload_kbps": up_kbps, "download_kbps": down_kbps}).json()["id"]
    pkg_id = client.post("/internet-packages", headers=hdr, json={"name": f"Daily {slug}", "code": f"PKG-{slug}", "package_type": "TIME_BASED", "price": "300.00", "currency_code": "KES", "bandwidth_profile_id": bw_id, "validity_minutes": 1440}).json()["id"]
    cust_id = client.post("/customers", headers=hdr, json={"full_name": f"Sub {slug}", "primary_phone_e164": "+254712000111", "customer_type": "REGISTERED"}).json()["id"]
    acct_id = client.post(f"/customers/{cust_id}/network-accounts", headers=hdr, json={"account_type": "HOTSPOT", "username": f"user_{slug}"}).json()["id"]
    return {"tid": tid, "hdr": hdr, "bw_id": bw_id, "pkg_id": pkg_id, "cust_id": cust_id, "acct_id": acct_id, "username": f"user_{slug}"}

a = setup_isp("alpha", ip_a, 5000, 10000)
b = setup_isp("beta", ip_b, 1000, 2000)

# Provision active subscribers on Alpha and Beta via live HTTP API (sync-account)
assert client.post(f"/radius/accounts/{a['acct_id']}/sync", headers=a["hdr"], json={"network_password": "alphaLivePass1", "bandwidth_profile_id": a["bw_id"]}).status_code == 200
assert client.post(f"/radius/accounts/{b['acct_id']}/sync", headers=b["hdr"], json={"network_password": "betaLivePass1", "bandwidth_profile_id": b["bw_id"]}).status_code == 200

# Verify API tenant isolation: Beta cannot see Alpha's customer
assert len(client.get("/customers", headers=b["hdr"]).json()) == 1
assert client.get(f"/customers/{a['cust_id']}", headers=b["hdr"]).status_code == 404
print(f"API_ONBOARDING_AND_ISOLATION_OK tenant_a={a['tid']} tenant_b={b['tid']}")
admin_e.dispose()
PY

echo "=== 5. RESTART FREERADIUS TO LOAD NEW NAS CLIENTS & RUN LIVE AUTH + ACCT + CELERY ==="
docker compose -p "$PROJECT" restart freeradius
for i in $(seq 1 20); do
  if [ "$(docker inspect --format='{{.State.Health.Status}}' "${PROJECT}-freeradius-1")" = "healthy" ]; then
    break
  fi
  sleep 1
done

# Live UDP 1812 Auth (Tenant A accepted with 5000k/10000k; Tenant B accepted with 1000k/2000k; cross-tenant rejected)
OUT_A=$(printf 'User-Name = "user_alpha"\nUser-Password = "alphaLivePass1"\nNAS-IP-Address = %s\n' "$IP_A" \
  | docker exec -i "${PROJECT}-nas-a" radclient -r 2 -t 3 -x freeradius:1812 auth "sec-alpha-12345" 2>&1 || true)
echo "$OUT_A" | grep -q "Received Access-Accept" || { echo "AUTH_A_FAILED: $OUT_A"; exit 1; }
echo "$OUT_A" | grep -q "5000k/10000k" || { echo "RATE_A_MISSING: $OUT_A"; exit 1; }

OUT_B=$(printf 'User-Name = "user_beta"\nUser-Password = "betaLivePass1"\nNAS-IP-Address = %s\n' "$IP_B" \
  | docker exec -i "${PROJECT}-nas-b" radclient -r 2 -t 3 -x freeradius:1812 auth "sec-beta-12345" 2>&1 || true)
echo "$OUT_B" | grep -q "Received Access-Accept" || { echo "AUTH_B_FAILED: $OUT_B"; exit 1; }
echo "$OUT_B" | grep -q "1000k/2000k" || { echo "RATE_B_MISSING: $OUT_B"; exit 1; }

OUT_CROSS=$(printf 'User-Name = "user_alpha"\nUser-Password = "alphaLivePass1"\nNAS-IP-Address = %s\n' "$IP_B" \
  | docker exec -i "${PROJECT}-nas-b" radclient -r 2 -t 3 -x freeradius:1812 auth "sec-beta-12345" 2>&1 || true)
echo "$OUT_CROSS" | grep -q "Received Access-Reject" || { echo "AUTH_CROSS_FAILED: $OUT_CROSS"; exit 1; }
echo "LIVE_FREERADIUS_MULTI_TENANT_AUTH_OK"

# Live UDP 1813 Accounting Start + Stop -> Celery worker bridge -> UsageAggregate
NOW_TS=$(date +%s)
printf 'Acct-Status-Type = Start\nUser-Name = "user_alpha"\nAcct-Session-Id = "m195-s1"\nNAS-IP-Address = %s\nEvent-Timestamp = %s\n' "$IP_A" "$NOW_TS" \
  | docker exec -i "${PROJECT}-nas-a" radclient -r 1 -t 2 freeradius:1813 acct "sec-alpha-12345" >/dev/null
printf 'Acct-Status-Type = Stop\nUser-Name = "user_alpha"\nAcct-Session-Id = "m195-s1"\nNAS-IP-Address = %s\nAcct-Session-Time = 240\nAcct-Input-Octets = 600000\nAcct-Output-Octets = 1800000\nAcct-Terminate-Cause = User-Request\nEvent-Timestamp = %s\n' "$IP_A" "$((NOW_TS + 240))" \
  | docker exec -i "${PROJECT}-nas-a" radclient -r 1 -t 2 freeradius:1813 acct "sec-alpha-12345" >/dev/null

docker exec -i "${PROJECT}-backend-1" python - <<'PY'
from app.celery_app import sync_radacct_sessions_task
r1 = sync_radacct_sessions_task.delay().get(timeout=20)
r2 = sync_radacct_sessions_task.delay().get(timeout=20)
print("LIVE_CELERY_BRIDGE_1:", r1)
print("LIVE_CELERY_BRIDGE_2_IDEMPOTENT:", r2)
assert r1["created"] == 1 and r1["closed"] == 1
assert r2["created"] == 0 and r2["updated"] == 0
PY

echo "M195_LIVE_DOCKER_STAGING_REHEARSAL_PASSED"
