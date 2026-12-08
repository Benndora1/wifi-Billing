#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REMOTE_DIR="${REPO_ROOT}/infrastructure/remote-testing"
REMOTE_ENV="${REMOTE_DIR}/.env.remote"

if [[ ! -f "${REPO_ROOT}/.env" ]]; then
  echo "ERROR: ${REPO_ROOT}/.env not found. Copy .env.example to .env first." >&2
  exit 1
fi

if [[ ! -f "${REMOTE_ENV}" ]]; then
  echo "ERROR: ${REMOTE_ENV} not found." >&2
  echo "Copy ${REMOTE_DIR}/.env.remote.example to ${REMOTE_ENV} and set REMOTE_PUBLIC_URL." >&2
  exit 1
fi

# Load remote overrides safely
set -a
# shellcheck disable=SC1090
source "${REMOTE_ENV}"
set +a

REMOTE_PUBLIC_URL="${REMOTE_PUBLIC_URL:-}"
REMOTE_PROXY_PORT="${REMOTE_PROXY_PORT:-8080}"

if [[ ! "${REMOTE_PUBLIC_URL}" =~ ^https://[^/]+$ ]]; then
  echo "ERROR: REMOTE_PUBLIC_URL must be an https:// origin with no trailing slash (got: '${REMOTE_PUBLIC_URL}')." >&2
  exit 1
fi

if [[ "${REMOTE_PUBLIC_URL}" == *"replace-with-your-ngrok-domain"* ]]; then
  echo "ERROR: Replace the placeholder REMOTE_PUBLIC_URL in ${REMOTE_ENV} with your real ngrok HTTPS URL." >&2
  exit 1
fi

cd "${REPO_ROOT}"

echo "Validating merged Docker Compose configuration..."
docker compose \
  --env-file .env \
  --env-file "${REMOTE_ENV}" \
  -f docker-compose.yml \
  -f infrastructure/remote-testing/docker-compose.remote.yml \
  config --quiet

echo "Starting WiFlow remote-testing stack (private DB/Redis/FreeRADIUS bound to 127.0.0.1)..."
docker compose \
  --env-file .env \
  --env-file "${REMOTE_ENV}" \
  -f docker-compose.yml \
  -f infrastructure/remote-testing/docker-compose.remote.yml \
  up -d --build

echo ""
echo "=== WiFlow Remote-Testing Stack Started ==="
echo "Local reverse proxy: http://127.0.0.1:${REMOTE_PROXY_PORT}"
echo ""
echo "Next step — start ngrok in a separate terminal (stop it when testing ends):"
if [[ -n "${REMOTE_NGROK_DOMAIN:-}" ]]; then
  echo "  ngrok http --url=${REMOTE_NGROK_DOMAIN} 127.0.0.1:${REMOTE_PROXY_PORT}"
else
  echo "  ngrok http 127.0.0.1:${REMOTE_PROXY_PORT}"
fi
echo ""
echo "Tester URLs (synthetic test data only):"
echo "  Marketing site : ${REMOTE_PUBLIC_URL}/"
echo "  Captive portal : ${REMOTE_PUBLIC_URL}/portal/p/<tenant-slug>"
echo "  ISP dashboard  : ${REMOTE_PUBLIC_URL}/app/login"
echo "  API health     : ${REMOTE_PUBLIC_URL}/api/v1/health/live"
echo ""
echo "Sandbox payment callback base URL (only when Stage B is explicitly authorized):"
echo "  ${REMOTE_PUBLIC_URL}"
