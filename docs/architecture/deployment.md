# Deployment

How Nexora runs, from one laptop to a small private fleet. Everything below describes what exists today; high
availability and TLS termination are listed as production upgrades, not as current features.

## Components and what they need

| Component | Runs where | Needs | Listens on |
|-----------|-----------|-------|------------|
| PostgreSQL 17 | One host (Compose service `postgres`) | Persistent volume | 5432 (loopback by default) |
| Redis 7 | One host (Compose service `redis`) | Nothing persistent (`--appendonly no --save ""`) | 6379 (loopback by default) |
| Coordinator | One host (`python -m nexora_coordinator`) | PostgreSQL, Redis, three secrets | 8000 (`NEXORA_HTTP_PORT`) |
| Dashboard | The coordinator's host, or any host that can reach it | Node 20+, the coordinator URL and operator token | 3000 |
| Agent | **Every** compute node | Python 3.12 (or the packaged agent), Docker for container tasks | 127.0.0.1:8477 (health, loopback only) |

Agents open outbound HTTP connections only. A node behind NAT or a firewall needs no inbound rule.

## Topologies

```mermaid
flowchart TB
    subgraph "Single machine (development, demo)"
        L1["dev_cluster.py: coordinator + agent(s) + dashboard"] --- L2[("Compose: PostgreSQL + Redis")]
    end
    subgraph "Small private fleet (the target)"
        C["Control host: coordinator, dashboard, PostgreSQL, Redis"]
        W["Windows node: agent"] -- "Tailscale" --> C
        X["Linux GPU node: agent"] -- "Tailscale" --> C
        M["macOS node: agent"] -- "Tailscale" --> C
    end
```

For the fleet, install [Tailscale](https://tailscale.com/) on every machine (see
[installation](../infrastructure/installation.md)) and point each agent at the coordinator's tailnet address. Tailscale
provides the encryption and the authentication between machines; Nexora itself serves plain HTTP (see the
[security model](security-model.md)).

## Configuration

Every setting is an environment variable; nothing is read from a file the process writes. Copy `.env.example` to `.env`.

| Variable | Component | Meaning |
|----------|-----------|---------|
| `NEXORA_DATABASE_URL`, `NEXORA_REDIS_URL` | Coordinator | Backing services |
| `NEXORA_SECRET_KEY` | Coordinator | 32+ characters; signs pagination cursors only |
| `NEXORA_AUTH_JOIN_TOKEN` | Coordinator | Prefix `dmj_`, 32+ characters; lets an agent register |
| `NEXORA_AUTH_OPERATOR_TOKEN` | Coordinator | Prefix `dmo_`, 32+ characters; operator API access |
| `NEXORA_HTTP_HOST`, `NEXORA_HTTP_PORT` | Coordinator | Bind address (default `127.0.0.1:8000`) |
| `NEXORA_SCHEDULER_*`, `NEXORA_FAILOVER_*` | Coordinator | Tuning; defaults suit a fleet of tens of nodes |
| `NEXORA_AGENT_COORDINATOR_URL`, `NEXORA_AGENT_JOIN_TOKEN` | Agent | Where to register and with what |
| `NEXORA_AGENT_NODE_NAME`, `NEXORA_AGENT_STATE_DIR` | Agent | Display name; where identity and the delivery queue live |
| `NEXORA_AGENT_EXECUTION_ENGINE` | Agent | `docker` (default) or `local` (development only) |
| `NEXORA_COORDINATOR_URL`, `NEXORA_OPERATOR_TOKEN` | Dashboard | Server-side proxy target and credential |

The coordinator refuses to start with missing or short secrets, and `repr` of every secret is masked.

## Bring-up order

1. `docker compose up -d` waits on health checks for PostgreSQL and Redis.
2. `alembic upgrade head` (from `coordinator/`) applies migrations; the coordinator checks the schema revision on
   start and refuses to run against a database that is behind.
3. Start the coordinator; confirm `GET /health` reports `database: ok` and `redis: ok`.
4. Start the dashboard (`next start`) with the coordinator URL and operator token.
5. Start an agent on each node. It registers, becomes `idle` and appears in the Nodes page within a heartbeat.

`python scripts/dev_cluster.py` does all of this on one machine for development and demonstrations.

## Running as a service

The processes are ordinary long-running programs with structured JSON logs on stdout, so any supervisor works:
`systemd` units on Linux, `launchd` on macOS, a scheduled task or NSSM on Windows. Required behaviour is only
"restart on failure". The agent and the coordinator both recover cleanly from a restart (see the
[runbooks](../runbooks/node-recovery.md)).

## Upgrades

1. Stop agents or let them retry (they queue results and logs durably and reconnect).
2. Apply migrations, restart the coordinator, then restart agents.
3. Migrations are forward-only and additive in v1; rolling back means restoring a database backup.
   Coordinator and agent versions are released in lockstep (see [release model](../engineering/release-model.md)).

## Backup and capacity

Back up PostgreSQL (`pg_dump` or volume snapshots); Redis holds nothing that cannot be rebuilt in one heartbeat
interval. Measured limits on a small, loaded machine are in the [benchmark reports](../testing/benchmark-reports.md): a
single coordinator absorbed about 65–79 heartbeats per second, which is roughly 350 nodes at the default 5-second
interval.

## Not yet provided

TLS termination (use a reverse proxy or Tailscale), a highly available coordinator, a managed PostgreSQL, secrets
management beyond environment variables, and automated agent updates. See the
[roadmap](../product/roadmap.md) and the [architecture review](../architecture-review.md).
