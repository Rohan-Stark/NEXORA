# Runbook: coordinator recovery

The coordinator process is down, restarting repeatedly, or the API returns 5xx.

## Symptoms

- The dashboard shows "Coordinator unreachable" or error banners; `GET /health` fails or returns `503`.
- Agents log `api.unreachable`, `api.timeout`, `heartbeat.retry` and go `offline` locally. Nodes turn `offline` in the
  console once it is back and the heartbeat gap is visible.
- No new tasks are placed.

## Impact

| Area | During the outage |
|------|-------------------|
| Tasks already running on agents | Keep running. The agent does not stop work because the coordinator is unreachable |
| Results and logs | Queued durably on each agent and delivered in order after reconnect (tested: a task that finished during a network blackhole reported success and delivered every output line exactly once) |
| New submissions and scheduling | Unavailable until recovery |
| Data | PostgreSQL holds the truth; nothing is lost with the coordinator process |

## Diagnose

1. **Process and logs.** Read the coordinator's JSON log. Startup refusals are explicit: a missing or short secret, an
   unreachable database, or a schema revision behind the code (`SCHEMA_REVISION`).
2. **Dependencies.** `GET /health` reports `postgres` and `redis` separately; `?probe=live` says only that the process is up.
   - `postgres: error` means the coordinator cannot do its job; see below.
   - `redis: error` alone is **degraded**, not down: see the [Redis runbook](redis-recovery.md).
3. **Port and bind.** `NEXORA_HTTP_HOST` defaults to `127.0.0.1`; an agent on another machine needs a reachable address.
4. **Migrations.** After an upgrade, `alembic upgrade head` (from `coordinator/`) must have run.

## Recover

1. Fix the cause (restore PostgreSQL, correct the setting, apply the migration).
2. Start the coordinator: `python -m nexora_coordinator` (or restart the service). On start it verifies the schema and
   begins the scheduler loop, the liveness sweeper and the failover worker.
3. Agents reconnect on their own with backoff (no restart needed) and re-register under the same identity; the delivery
   queues drain.
4. Start the dashboard if it stopped; it needs only the coordinator URL and token.

## Verify

`GET /health` returns `ok` for both dependencies, all expected nodes are `online` within about 45 s, the scheduler
status shows the loop `running`, and a small task completes.

## Caveats

- **Long outages.** Heartbeat timestamps are not refreshed while the coordinator is down. Right after a restart a node
  can look stale until its next heartbeat arrives (seconds). The failover manager uses a 40 s heartbeat timeout and a 120 s
  grace for running tasks; an outage much longer than these has **not** been tested end to end. If a task is moved while
  its original run is still alive, the old run's reports are rejected (`STALE_ATTEMPT`) and the agent is told to stop it.
- **Single instance.** v1 has one coordinator. Starting a second against the same database is safe for scheduling (an
  advisory lock elects one leader) but is not a supported high-availability setup.

## Prevent

Supervise the process, alert on `/health`, keep PostgreSQL backed up (`pg_dump`) and on durable storage, and keep
migrations a deliberate step in every upgrade.
