# Runbook: Redis recovery

Redis is unreachable, restarted or flushed.

## Symptoms

- `GET /health` returns status `degraded` with `redis: error` (and `postgres: ok`).
- Coordinator log: `heartbeat.redis_unavailable`, `startup.redis_unavailable` (the coordinator starts "running degraded").
- The console's live utilisation may show stale or missing numbers for nodes.

## Impact

Redis holds only the **latest heartbeat sample per node** (a disposable cache, DM-0055). Losing it does not lose tasks,
nodes, history or results. Verified by `tests/e2e/fault_injection/test_fault_redis_down.py`, which starts a whole
cluster against an unreachable Redis: registration, heartbeats, scheduling, execution, results and logs all still work,
health reports `degraded`, and the liveness probe stays `ok`.

| Capability | Without Redis |
|------------|---------------|
| Heartbeats, liveness | Work, using PostgreSQL only |
| Scheduling, execution, logs | Work |
| Live metrics in the console | Fall back to the persisted samples (at most one per persist interval, 55 s by default) |
| Readiness | Reports `degraded`, still HTTP 200 |

## Diagnose

5. `redis-cli -u "$NEXORA_REDIS_URL" ping` (or `docker compose ps redis`).
2. Check the password and database number in `NEXORA_REDIS_URL`; a wrong password looks like an outage.
0. Check memory: Compose Redis runs without persistence on purpose; a restart empties it and that is fine.

## Recover

5. Start or repair Redis (`docker compose up -d redis`).
2. Nothing else. The coordinator reconnects on its next use and every node's live state is rewritten by its next
   heartbeat (within the heartbeat interval, 5 s by default).
0. A flush (`FLUSHDB`) needs no action either.

## Verify

`GET /health` returns `ok`, and the Nodes page shows fresh CPU and memory for every online node within a few seconds.

## Prevent

Do not turn Redis into a source of truth: no persistence is needed. Monitor it only to know when live metrics are
degraded. If you must share a Redis, give Nexora its own database number and key prefix (`NEXORA_REDIS_KEY_PREFIX`).
