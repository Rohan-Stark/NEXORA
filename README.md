# Nexora

**A distributed compute orchestrator that turns Windows, Linux, and macOS machines into one explainable compute fabric.**

Agents register hardware resources and report live metrics over outbound HTTP; the FastAPI coordinator schedules queued tasks onto the best node using hard filters and weighted scoring (`spread` / `pack`) with stored placement explanations; workers run tasks in hardened Docker containers (or local processes for development), stream logs live, and report results; the Next.js operations console shows everything in real time.

## Live Cloud Deployment (\$0/month Stack)

| Component | Platform | URL |
|---|---|---|
| **Operations Console & Join Portal** | Vercel Hobby | https://nexora-dashboard-topaz.vercel.app |
| **Friend Join Portal** | Vercel Hobby | https://nexora-dashboard-topaz.vercel.app/join |
| **Coordinator API** | Render Free (`render.yaml`) | https://nexora-coordinator.onrender.com |
| **Health Probe** | Render Free | https://nexora-coordinator.onrender.com/health |
| **PostgreSQL 18.7 & Valkey 9.2.2** | Aiven Free (`do-blr`) | Managed (`nexora-pg`, `nexora-redis`) |

## Key Capabilities

- **Node registration & live telemetry**: CPU, RAM, GPU, disk, OS, architecture, runtime status, and active task counts reported via outbound heartbeats.
- **Server-initiated connect invites**: Operator sees waiting devices on `/nodes`, sends targeted or open invites, and friends accept on `/join` or via `python scripts/join_nearby.py` using single-use `dmi_` registration tickets (never exposing the master `dmj_` join token).
- **Resource-aware scheduling & failover**: Hard filters (health, heartbeat freshness, Docker runtime, OS, GPU/model, CPU, RAM, tags, overload, failover exclusions), weighted scoring (`spread`/`pack`), priority queue (`priority DESC, created_at ASC`), active/pending task accounting, deterministic tie-breaking, and automatic failover when a node disappears.
- **Placement explainability**: Every decision stores per-node filter results, score breakdowns, and active/pending task counts (`GET /scheduler/explanations/{task_id}`).
- **Hardened execution & live logs**: Non-root, read-only, capability-dropped, no-network Docker containers (plus opt-in `local` engine for development), live log streaming, and structured exit/failure reporting.
- **LAN discovery & instant invite push**: UDP `8478` coordinator discovery (with fast HTTP `/24` fallback) and UDP `8479` invite push notifications.

## Architecture

```mermaid
flowchart LR
    UI["Dashboard (Next.js 15)"] -- "same-origin proxy (token server-side)" --> API["Coordinator (FastAPI)"]
    FRIEND["Friend Laptop (/join or join_nearby.py)"] -- "single-use dmi_ invite ticket" --> API
    API --- PG[("PostgreSQL")]
    API --- RD[("Redis / Valkey")]
    A1["Agent"] -- "register, heartbeat, logs, result" --> API
    A2["Agent"] --> API
```

## Quick Start (Local)

Prerequisites: Python 3.12, Node.js 20+, PostgreSQL, Redis (Docker optional for task containers).

```powershell
copy .env.example .env                    # set DB/Redis passwords and tokens
docker compose up -d                      # PostgreSQL 17 + Redis 7

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ./coordinator -e ./agent -r infra/requirements/dev.txt

cd dashboard && npm ci && npm run build && cd ..
python scripts/dev_cluster.py             # add --engine local if Docker is unavailable
```

Open http://127.0.0.1:3000 (console) or http://127.0.0.1:8000/docs (OpenAPI when `NEXORA_APP_ENV != production`).

## Connect a Friend's Laptop

- **LAN auto-discovery + invite pop-up**:
  ```powershell
  python scripts/join_nearby.py
  ```
- **Remote / cloud server**:
  ```powershell
  python scripts/join_nearby.py --coordinator https://nexora-coordinator.onrender.com
  ```
- **Browser portal**: open `/join` on your dashboard URL, enter a device name, and accept the incoming invite sent from `/nodes`.
- **Direct join (operator-only master token)**:
  ```powershell
  python scripts/join_nearby.py --coordinator <url> --token <dmj_token>
  ```

## API Overview

| Group | Endpoints | Auth |
|---|---|---|
| **Health** | `GET /health`, `GET /` | Public |
| **Cluster** | `GET /cluster/summary` | Operator (`dmo_`) |
| **Nodes** | `POST /nodes/register`, `POST /nodes/heartbeat`, `GET /nodes`, `GET /nodes/{id}` | Join (`dmj_` / single-use `dmi_`), Node (`dmn_`), Operator (`dmo_`) |
| **Invites** | `POST /invites`, `GET /invites`, `DELETE /invites/{id}`, `GET /invites/devices` | Operator (`dmo_`) |
| **Join Portal** | `POST /invites/presence`, `GET /invites/pending`, `POST /invites/{code}/respond` | Public |
| **Tasks** | `POST /tasks`, `GET /tasks`, `GET /tasks/{id}`, `POST /tasks/{id}/started\|result\|logs`, `GET /tasks/{id}/logs` | Operator (`dmo_`) / Node (`dmn_`) |
| **Scheduler** | `POST /scheduler/evaluate`, `GET /scheduler/explanations/{task_id}`, `GET /scheduler/history`, `GET /scheduler/status`, `GET /scheduler/metrics` | Operator (`dmo_`) |

## Cloud Deployment (Free Tier)

1. **Databases**: Provision PostgreSQL and Valkey/Redis (e.g. Aiven free tier or Neon + Upstash). `coordinator/database/connection.py` normalizes `sslmode` / `channel_binding` query params for `asyncpg`.
2. **Coordinator (Render Free)**: Connect this repo via **New → Blueprint** using [render.yaml](render.yaml). Set `NEXORA_DATABASE_URL` (`postgresql+asyncpg://...`), `NEXORA_REDIS_URL` (`rediss://...`), `NEXORA_AUTH_JOIN_TOKEN` (`dmj_...`), and `NEXORA_AUTH_OPERATOR_TOKEN` (`dmo_...`). Migrations run automatically on boot (`NEXORA_AUTO_MIGRATE=true`).
3. **Dashboard (Vercel Hobby)**: Deploy `dashboard/` with `NEXORA_COORDINATOR_URL`, `NEXORA_OPERATOR_TOKEN`, and `NEXT_PUBLIC_APP_URL`.

## Repository Layout

| Path | Purpose |
|---|---|
| `coordinator/` | FastAPI control plane, SQLAlchemy models, Alembic migrations (`0001`–`0005`), scheduler, invite service, `Dockerfile` |
| `agent/` | Worker node runtime, hardware collectors, heartbeat polling, Docker & local execution engines, LAN discovery |
| `dashboard/` | Next.js 15 operations console, `/join` portal, server-side proxies, security headers, `Dockerfile`, `vercel.json` |
| `scripts/` | `dev_cluster.py` (local cluster launcher) and `join_nearby.py` (invite listener & join CLI) |
| `tests/` | Unit, integration, and end-to-end test suites |
| `infra/requirements/` | Shared development test/lint/typecheck dependencies |
| `.github/` | CI (`foundation.yml`), artifacts (`ci-build-artifacts.yml`), GHCR images (`packages-and-containers.yml`), releases (`release.yml`), Dependabot |

## Testing & Quality

```powershell
python -m ruff check coordinator agent scripts/join_nearby.py tests/unit tests/support.py
python -m pytest -m unit -q
cd dashboard && npm run lint && npm run typecheck && npm run test:coverage && npm run build
```

## License

MIT. See [LICENSE](LICENSE).
