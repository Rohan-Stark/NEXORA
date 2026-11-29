# Cluster and dashboard API

Operator-authenticated (`Authorization: Bearer <operator token>`). Errors use the coordinator's standard
envelope. These read endpoints exist for the operations console ([Dashboard design](../architecture/dashboard-design.md));
anything that can call the coordinator can use them.

| Method and path | Purpose |
|-----------------|---------|
| `GET /cluster/summary` | Counts, capacity, liveness findings, activity per time bucket and the latest events, in one read |
| `GET /scheduler/status` | Whether the scheduling loop runs in this process, its configuration and the last cycle |

Related additions: `priority` on tasks (below) and `task_name` on `GET /scheduler/history` items.

## `GET /cluster/summary`

| Parameter | Default | Range | Meaning |
|-----------|---------|-------|---------|
| `window_hours` | 24 | 1 to 168 | Span of the activity series |
| `bucket_minutes` | 60 | one of 5, 10, 15, 30, 60, 180, 360, 1440 (`ValidationFailed` otherwise) | Size of one bucket |
| `recent` | 8 | 1 to 25 | Length of each "recent" list |

`window_hours * 60 / bucket_minutes` may not exceed 200 buckets (422 otherwise). Buckets are aligned to the epoch
and the series always has every bucket, zero-filled, so a chart does not shift between polls.

```json
{
  "generated_at": "2026-01-15T12:00:00.000Z",
  "window_hours": 24,
  "bucket_minutes": 60,
  "nodes": {"total": 3, "online": 2, "busy": 0, "offline": 1, "gpu": 1, "stale": 0},
  "tasks": {"total": 10, "created": 0, "queued": 2, "assigned": 1, "running": 2, "success": 4, "failed": 1},
  "resources": {
    "cpu_cores":  {"total": 24, "online": 16, "reserved": 4, "available": 12},
    "memory_mib": {"total": 49152, "online": 32768, "reserved": 4096, "available": 28672},
    "gpu_nodes":  {"total": 1, "online": 1, "reserved": 0}
  },
  "liveness": {"heartbeat_interval_seconds": 5, "offline_after_seconds": 45, "stale_after_seconds": 10},
  "activity": [{"start": "2026-01-15T11:00:00.000Z", "created": 3, "succeeded": 2, "failed": 0, "placed": 3, "unschedulable": 1}],
  "unresponsive_nodes": [{"id": "...", "hostname": "worker-3", "os_type": "linux", "status": "offline",
                          "registered_at": "...", "last_seen_at": "...", "status_changed_at": "..."}],
  "stale_nodes": [],
  "recovered_nodes": [],
  "recent": {"registrations": [], "executions": [], "failures": [], "placements": []}
}
```

Definitions:

- **Capacity** is reservation based, what the scheduler sees. `total` is every registered node, `online` excludes
  offline nodes, `reserved` is what assigned and running tasks hold on live nodes, `available = online - reserved`
  (never negative). It is not measured load; per-node load is in `GET /nodes`.
- **Stale** is a node that is not yet offline whose newest heartbeat is older than `stale_after_seconds` (twice the
  heartbeat interval). The newest heartbeat is the live state in Redis, falling back to PostgreSQL (DM-0046).
- **Recovered** is a node that is alive and changed status in the last 30 minutes, long after it registered.
- **Activity** counts tasks created, tasks completed successfully and failed (by completion time), and scheduler
  decisions (`placed`, `unschedulable`) per bucket.
- `unresponsive_nodes`, `stale_nodes` and `recovered_nodes` list at most 20 nodes each.
- `recent.executions` are the latest finished tasks, `recent.failures` the latest failed ones, each with the node
  and duration; `recent.placements` are the latest scheduler decisions.

## `GET /scheduler/status`

```json
{
  "enabled": true,
  "loop_running": true,
  "version": "1.0",
  "strategy": "spread",
  "interval_seconds": 2.0,
  "failover_enabled": true,
  "require_container_runtime": true,
  "weights": {"cpu": 0.3, "ram": 0.3, "gpu": 0.25, "health": 0.1, "failures": 0.05},
  "last_cycle_at": "2026-01-15T11:59:58.000Z",
  "last_cycle": {"considered": 3, "placed": 2, "unschedulable": 1, "conflicts": 0, "failovers": 0,
                 "skipped": false, "duration_seconds": 0.021}
}
```

`loop_running` and `last_cycle` describe the process that answered; both are in memory and `null` or `false`
until a cycle has run. `skipped` is true when another coordinator held the scheduling lock.

## Task `priority`

`POST /tasks` accepts `priority` (integer 0 to 100, default 0, higher first). It is returned by `GET /tasks` and
`GET /tasks/{id}`. The scheduler serves the queue by `priority DESC, created_at, id`; priority never preempts
a running task (DM-0045).
