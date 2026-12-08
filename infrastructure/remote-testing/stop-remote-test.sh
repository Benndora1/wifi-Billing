#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REMOTE_DIR="${REPO_ROOT}/infrastructure/remote-testing"
REMOTE_ENV="${REMOTE_DIR}/.env.remote"

cd "${REPO_ROOT}"

ENV_ARGS=(--env-file .env)
if [[ -f "${REMOTE_ENV}" ]]; then
  ENV_ARGS+=(--env-file "${REMOTE_ENV}")
fi

echo "Stopping WiFlow remote-testing Docker stack..."
docker compose \
  "${ENV_ARGS[@]}" \
  -f docker-compose.yml \
  -f infrastructure/remote-testing/docker-compose.remote.yml \
  down

echo ""
echo "Docker stack stopped. Remember to stop your ngrok tunnel (Ctrl+C or 'pkill ngrok') if still running."
