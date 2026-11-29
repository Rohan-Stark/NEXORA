# Local development

Policy: DM-0008. Skill: `.claude/skills/infrastructure_skill.md`.

## What runs in Compose today

| Service | Image | Host binding | Purpose |
|---------|-------|--------------|---------|
| `postgres` | `postgres:17-alpine` | `127.0.0.1:${NEXORA_POSTGRES_PORT:-5432}` | Source of truth (DM-0011) |
| `redis` | `redis:7-alpine` | `127.0.0.1:${NEXORA_REDIS_PORT:-6379}` | Liveness and fan-out; password required, persistence off because data is disposable |
| `coordinator` (opt-in profile) | local Python 3.12 build | `127.0.0.1:${NEXORA_HTTP_PORT:-8000}` | API, recovery and retention workers; requires a migrated database |

Both have healthchecks. The project name is `nexora`; volume `nexora-postgres-data` stores database
files.

## Adding application services

The coordinator profile is available now; see [coordinator operations](../api/coordinator.md) for
migration and startup order. The dashboard runs outside Compose (see Dashboard below). Application services use:

- Multi-stage Dockerfile, non-root user, `.dockerignore`.
- `depends_on` with `condition: service_healthy` on PostgreSQL and Redis.
- Configuration through `NEXORA_*` variables added to `.env.example` in the same change.

The agent is not run in Compose for real use: it must run on the node it measures, directly on the host
with access to that host's Docker daemon. A Compose profile for a local test agent may be added for
integration tests.

## Connectivity model

```mermaid
flowchart LR
    subgraph Tailnet
        C[Coordinator host]
        N1[Node host 1]
        N2[Node host 2]
    end
    N1 -->|outbound| C
    N2 -->|outbound| C
```

Single-machine development needs no Tailscale: everything is on `127.0.0.1`.

## Dashboard

With the coordinator running (its operator token is `NEXORA_AUTH_OPERATOR_TOKEN`), start the console from `dashboard/` with `NEXORA_COORDINATOR_URL` and `NEXORA_OPERATOR_TOKEN` set in `.env.local` (see `dashboard/README.md`). The token stays on the dashboard server; the browser only talks to the dashboard. See [Dashboard design](../architecture/dashboard-design.md).

## Build pipeline

`.github/workflows/foundation.yml` defines strict documentation, Compose configuration, and a
coordinator job with real service containers, lint, type checking and combined test coverage.

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| `required variable ... is missing` | `.env` absent or incomplete; copy `.env.example` |
| Port already in use | Change `NEXORA_POSTGRES_PORT` or `NEXORA_REDIS_PORT` in `.env` |
| Postgres password change ignored | Password is set at first initialization; run `docker compose down -v` to recreate data |
| Container unhealthy | `docker compose logs <service>` |
