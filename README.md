# WiFiFlow

Multi-tenant Wi-Fi Billing and ISP Management SaaS.

See [documentation/ANTIGRAVITY_GUIDE.md](documentation/ANTIGRAVITY_GUIDE.md) for the product and architecture baseline, and [documentation/ROUTER_SECURITY_AND_OPERATIONS.md](documentation/ROUTER_SECURITY_AND_OPERATIONS.md) for router credential encryption and pre-production MikroTik lab requirements.

## Repository Structure

```text
wiflow/
├── backend/                # FastAPI application, tests, requirements
├── frontend/               # Turborepo monorepo (Next.js + TypeScript + Tailwind CSS)
│   ├── apps/isp-dashboard/ # ISP dashboard application
│   └── packages/types/     # Shared TypeScript contracts
├── infrastructure/         # Dockerfiles, Nginx, FreeRADIUS, monitoring configs
├── documentation/          # Architecture and engineering guides
├── scripts/                # Operational helper scripts
├── docker-compose.yml      # Local container stack (PostgreSQL, Redis, Backend, Frontend)
└── .env.example            # Documented environment variables
```

## Prerequisites

### Native Local Development
- Python 3.12+ (recommended: 3.12)
- Node.js 22+ and npm 11+
- PostgreSQL 16+ (running on port `5432`)
- Redis 7+ (running on port `6379`)

### Docker Development
- Docker Engine + Docker Compose v2

## Quick Start

### 1. Configure Environment Variables

```bash
cp .env.example .env
```

Update `DATABASE_URL`, `POSTGRES_*`, and `REDIS_URL` in `.env` to match your local PostgreSQL and Redis credentials. Never commit `.env`.

If running PostgreSQL natively, create a local database and role:

```bash
sudo -u postgres psql -c "CREATE USER wiflow WITH PASSWORD 'change_me_in_local_env';"
sudo -u postgres psql -c "CREATE DATABASE wiflow OWNER wiflow;"
```

### 2. Run Backend (FastAPI)

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements/dev.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Verify health endpoints:
- Liveness: `GET http://localhost:8000/api/v1/health/live`
- Readiness (PostgreSQL + Redis): `GET http://localhost:8000/api/v1/health`
- OpenAPI docs: `http://localhost:8000/api/v1/docs`

### 3. Run Frontend (Next.js via Turborepo)

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000` to view the ISP Dashboard foundation page and live backend health status.

### 4. Run with Docker Compose (when Docker is installed)

> **Note:** `docker-compose.yml` and the Dockerfiles under `infrastructure/docker/` are included so the project can transition to Docker cleanly, but **have not been runtime-tested on this development host** because Docker Engine is not installed locally.

```bash
cp .env.example .env
docker compose up --build
```

## Quality Checks & Tests

### Backend
```bash
cd backend
source .venv/bin/activate
ruff check .
mypy app tests
pytest -v
```

### Frontend
```bash
cd frontend
npm run typecheck
npm run lint
npm run build
```
# wifi-Billing
