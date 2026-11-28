# System design

The Phase 2 coordinator implements the services and the liveness, task-recovery and retention workers
below. The scheduler loop and agent in the design diagram are future consumers, not running services.
The [operations guide](../api/coordinator.md) describes the deployed boundary and readiness checks.
Domain terms: [domain model](domain-model.md). Boundaries: [service boundaries](service-boundaries.md).

## Runtime topology

```mermaid
flowchart LR
    D[Dashboard server side] -->|operator token| API
    A[Agent] -->|join token, node token| API
    subgraph Coordinator
        API --> NS[nodes]
        API --> HS[heartbeats]
        API --> TS[tasks]
        API --> LS[logs]
        SCH[scheduler loop] --> TS
        SCH --> NS
        SW[sweepers and janitor] --> NS
        SW --> TS
        HS --> NS
        HS --> TS
        LS --> TS
    end
    NS --> PG[(PostgreSQL)]
    TS --> PG
    LS --> PG
    HS --> PG
    HS --> RD[(Redis)]
    NS --> RD
```

- One process runs the API and the background workers. Several processes may run against the same
  PostgreSQL and Redis; background workers are single-active through PostgreSQL advisory locks.
- The coordinator holds no per-agent connection state (DM-0013), so API replicas are interchangeable.

## Agent protocol summary (DM-0013)

- Transport: HTTP and JSON; the agent is always the client.
- The agent loops on `POST /nodes/heartbeat` every `heartbeat_interval_seconds` with jitter.
- Work arrives in the heartbeat response (`assignments`), stop orders likewise (`stop_tasks`).
  Assignment latency is therefore at most one heartbeat interval (5 s by default).
- The agent reports `started`, `result` and log batches on separate requests as events occur.
- Unacknowledged assignments are repeated in every heartbeat response until `started` or `result` arrives,
  so a lost response never loses work. The agent deduplicates on (`task_id`, `attempt`).
- Alternatives considered and rejected for the MVP: long-poll (more connection state, little gain at 5 s),
  WebSocket or gRPC streams (stateful, harder through proxies, no requirement for sub-second dispatch).

## Services (coordinator modules)

Module names replace the Phase 0 draft (`registry`, `execution`) so that each prompt-level service maps to exactly one module
(DM-0022). Shared rule: services call each other through interfaces and share a unit of work (one
database transaction) where a single state change spans two of them.

### Node Service (`nodes`)

| | |
|---|---|
| **Responsibilities** | Register and re-register nodes, update metadata, authenticate node tokens, own the node state machine, expose capacity snapshots |
| **Inputs** | Registration payloads; `record_liveness(node_id, at)`; `refresh_activity(node_id)` after task transitions; `mark_offline(node_id)` from the sweeper |
| **Outputs** | Node records; `NodeSnapshot` list (id, status, capacity, docker_available, reserved resources, latest measured usage) for the scheduler; status-change log events |
| **Dependencies** | PostgreSQL; Redis (latest metrics read for snapshots); `tasks` interface for reserved-resource sums |
| **Failure modes** | Duplicate `machine_id` race: resolved by the unique constraint and upsert. Invalid or reused token: rejected. PostgreSQL down: operations fail with `503`. Redis down: snapshots omit measured usage and the scheduler skips the overload filter and uses node id as tie-break |

### Heartbeat Service (`heartbeats`)

| | |
|---|---|
| **Responsibilities** | Process heartbeat samples, maintain live state in Redis, decide when to persist, update `last_seen_at`, reconcile the agent's `active_tasks` against coordinator state, build the response (assignments, stop orders), run the liveness sweeper |
| **Inputs** | `HeartbeatRequest` from an authenticated node |
| **Outputs** | `HeartbeatResponse`; Redis live hash and TTL key; `heartbeats` rows; calls `nodes.record_liveness`; flags to `tasks` for agent-lost handling |
| **Dependencies** | `nodes`, `tasks` interfaces; Redis; PostgreSQL |
| **Failure modes** | Redis down: falls back to writing `last_seen_at` on every heartbeat and the sample row on the 30 s schedule using PostgreSQL state; health reports `degraded`. Duplicate or out-of-order sequence: processed as a no-op except for building a fresh response. PostgreSQL down: `503`; the agent retries with backoff and its liveness lapses only if the outage exceeds `offline_after_seconds`; after recovery the first heartbeats restore state. Sweeper crash: advisory lock released, another instance takes over |

### Task Service (`tasks`)

| | |
|---|---|
| **Responsibilities** | Create and validate tasks, idempotent submission, own the task state machine, accept `started` and `result` reports, apply loss, timeout and retry policy, write `task_events`, serve task queries, run the task sweeper |
| **Inputs** | `TaskCreateRequest`; started and result reports; `assign(task_id, node_id, decision)` from the scheduler; sweeper ticks |
| **Outputs** | Task records; `ExecutionResult`; assignment lists for a node; queue listing for the scheduler; node activity notifications to `nodes` |
| **Dependencies** | `nodes` (activity refresh, existence checks); PostgreSQL |
| **Failure modes** | Concurrent transitions: compare-and-set conflict, one wins, the other gets `409` or retries. Stale or foreign reports: `409` or `403`. Duplicate reports: idempotent success. Sweeper races with an arriving report: compare-and-set ensures one outcome |

### Scheduler Service (`scheduler`)

| | |
|---|---|
| **Responsibilities** | Choose a node for each queued task and commit the placement. Contains the pure placement engine ([scheduler design](scheduler-design.md)) |
| **Inputs** | Queue slice from `tasks` (oldest first, up to `scheduler_batch_size`); `NodeSnapshot` list from `nodes`; wake-up signal on task submission |
| **Outputs** | A `PlacementDecision` per task (node and reason, or unschedulable and reason); committed assignments through `tasks.assign` |
| **Dependencies** | `tasks`, `nodes` interfaces; PostgreSQL advisory lock for single-active leadership. The placement engine itself has no I/O |
| **Failure modes** | Snapshot stale at commit time: commit re-validates under a node row lock and returns `placement_conflict`; the task stays `queued` and is retried next tick. Leader crash: lock released, another instance takes over within one tick. No feasible node: task stays `queued` with a recorded reason. Engine error on one task: logged, task skipped, others proceed |

### Log Service (`logs`)

| | |
|---|---|
| **Responsibilities** | Accept log batches, enforce limits, persist idempotently, serve log queries, report truncation |
| **Inputs** | `LogBatchRequest` from an authenticated node; query parameters from operators |
| **Outputs** | `LogBatchResponse`; `LogPage` |
| **Dependencies** | `tasks` interface (current attempt, owning node, status, cap counters); PostgreSQL |
| **Failure modes** | Duplicate batch: duplicates counted, not stored. Cap reached: excess dropped, `truncated = true`. Stale attempt: `409`. Oversized batch: `413`. PostgreSQL down: `503`; the agent buffers within a bounded memory budget and drops oldest with a system marker when full |

### API layer (`api`)

Authentication (join, node, operator tokens), scope resolution, request validation, error envelope,
correlation identifier, routing to services. Contains no business rules.

## Background workers

Each worker takes its own PostgreSQL advisory lock (`pg_try_advisory_lock`) so exactly one instance runs it.

| Worker | Interval | Job |
|--------|----------|-----|
| Scheduler loop | `scheduler_tick_seconds` (1 s) and on submission | Place queued tasks |
| Liveness sweeper | 5 s | Mark nodes `offline` when both liveness sources are stale; requeue their `assigned` tasks |
| Task sweeper | 10 s | Loss handling for `running` tasks on nodes offline past `node_lost_grace_seconds`; agent-lost handling; assignment timeout; run-timeout backstop |
| Retention janitor | 1 h | Delete expired heartbeats, logs and terminal tasks in bounded batches |

## Liveness and heartbeat persistence (DM-0017)

Redis keys (prefix `nexora:`):

| Key | Type | TTL | Content |
|-----|------|-----|---------|
| `node:{node_id}:live` | hash | `offline_after_seconds` | `received_at`, `session_id`, `sequence`, latest metrics, `docker_available`, `persisted_at` |

Per heartbeat, the Heartbeat Service:

1. Authenticates the node; rejects a `node_id` that differs from the token's node.
2. Ignores the sample (but still builds a response) if `sequence` is not greater than the stored one for the same `session_id`.
3. Writes the Redis hash and refreshes its TTL.
4. If `persisted_at` is absent or older than `heartbeat_persist_interval_seconds`, or `docker_available`
   or node status changed: inserts a `heartbeats` row and updates `nodes.last_seen_at`
   (and `docker_available`), then sets `persisted_at`.
5. If the node was `offline`, transitions it to `online` or `busy`.
6. Reconciles `active_tasks` and builds the response.

A node is declared `offline` only when its Redis key is absent **and** `last_seen_at` is older than
`offline_after_seconds`. This keeps correctness through a Redis flush (Redis absent, PostgreSQL recent) and
through PostgreSQL write throttling (PostgreSQL stale, Redis present).

Startup validation of the invariant: `offline_after_seconds > heartbeat_persist_interval_seconds + heartbeat_interval_seconds`
(45 > 30 + 5). Wall-clock decisions use the coordinator clock only.

## Reconciliation (agent versus coordinator)

For each heartbeat, with `active_tasks` as reported and `expected` the tasks `assigned` or `running` on the
node in PostgreSQL:

| Situation | Action |
|-----------|--------|
| Task in `expected` with state `assigned` | Include in `assignments` (repeats until acknowledged) |
| Task in `expected` with state `running`, absent from `active_tasks` | Increment a Redis miss counter; at `agent_lost_missed_heartbeats` consecutive misses the Task Service applies the loss policy (`agent_lost_task`). A task whose `started` arrived less than two intervals ago is exempt |
| Task in `active_tasks`, not in `expected` (requeued, finished, unknown, or different attempt) | Include in `stop_tasks`; the agent stops and removes the container |
| Task in `expected` as `running` and in `active_tasks` | No action; miss counter reset |

## Authentication and authorization (DM-0014)

| Credential | Issued | Grants |
|------------|--------|--------|
| Join token (`dmj_...`) | Configured on the coordinator by the operator | `POST /nodes/register` only |
| Node token (`dmn_...`) | Returned once by registration; hash stored | `POST /nodes/heartbeat`, `POST /tasks/{id}/started`, `POST /tasks/{id}/result`, `POST /tasks/{id}/logs`, only for the node's own identity and tasks |
| Operator token (`dmo_...`) | Configured on the coordinator | `GET /nodes`, `GET /nodes/{id}`, `POST /tasks`, `GET /tasks`, `GET /tasks/{id}`, `GET /tasks/{id}/logs` |
| None | | `GET /health` |

- Tokens are 32 random bytes, URL-safe base64, prefixed by kind. Comparison is constant-time. Node tokens
  are stored as SHA-256 (the input is high-entropy, so a slow hash adds nothing).
- Re-registration with the join token and the same `machine_id` returns the same `node_id` and a **new**
  node token; the old token stops working.
- Every request resolves to a principal with an `owner_scope` (`default` in the MVP); queries are always
  scoped (`future/multi-tenancy.md`).
- The dashboard holds the operator token on its server side only; browsers never receive it.
- Plain HTTP is acceptable on loopback and inside the Tailscale tailnet (encrypted by WireGuard). The
  coordinator must not be exposed to untrusted networks without TLS termination; that is outside the MVP.
- Task `environment` values are stored and returned in plain text. They are not a secret store;
  the API documentation says so, and logs never print them.

## Configuration parameters

All are environment variables validated at startup. Names follow `NEXORA_<AREA>_<NAME>`.

| Parameter | Variable | Default | Notes |
|-----------|----------|---------|-------|
| `heartbeat_interval_seconds` | `NEXORA_AGENT_HEARTBEAT_INTERVAL_SECONDS` | 5 | Sent to agents at registration; agent adds +/-10 % jitter |
| `heartbeat_persist_interval_seconds` | `NEXORA_LIVENESS_PERSIST_INTERVAL_SECONDS` | 30 | |
| `offline_after_seconds` | `NEXORA_LIVENESS_OFFLINE_AFTER_SECONDS` | 45 | Must exceed persist plus heartbeat interval |
| `node_lost_grace_seconds` | `NEXORA_TASKS_NODE_LOST_GRACE_SECONDS` | 120 | Measured from `nodes.status_changed_at` |
| `assignment_timeout_seconds` | `NEXORA_TASKS_ASSIGNMENT_TIMEOUT_SECONDS` | 600 | Covers image pull time |
| `run_timeout_grace_seconds` | `NEXORA_TASKS_RUN_TIMEOUT_GRACE_SECONDS` | 120 | Backstop beyond the task's own timeout |
| `agent_lost_missed_heartbeats` | `NEXORA_TASKS_AGENT_LOST_MISSED_HEARTBEATS` | 2 | |
| `scheduler_tick_seconds` | `NEXORA_SCHEDULER_TICK_SECONDS` | 1 | |
| `scheduler_batch_size` | `NEXORA_SCHEDULER_BATCH_SIZE` | 100 | Queued tasks examined per tick |
| `scheduler_strategy` | `NEXORA_SCHEDULER_STRATEGY` | `spread` | `spread` or `pack` |
| `allocatable_fraction` | `NEXORA_SCHEDULER_ALLOCATABLE_FRACTION` | 0.9 | Applied to CPU and memory |
| `overload_threshold_percent` | `NEXORA_SCHEDULER_OVERLOAD_THRESHOLD_PERCENT` | 95 | Measured CPU or RAM at or above excludes the node |
| `log_entries_per_task_max` | `NEXORA_LOGS_ENTRIES_PER_TASK_MAX` | 20000 | |
| `log_bytes_per_task_max` | `NEXORA_LOGS_BYTES_PER_TASK_MAX` | 10485760 | |
| `log_message_max_bytes` | `NEXORA_LOGS_MESSAGE_MAX_BYTES` | 8192 | |
| `log_batch_max_entries` | `NEXORA_LOGS_BATCH_MAX_ENTRIES` | 500 | Also 256 KiB body limit |
| `log_late_grace_seconds` | `NEXORA_LOGS_LATE_GRACE_SECONDS` | 600 | Logs accepted after completion |
| `retention_heartbeats_days` | `NEXORA_RETENTION_HEARTBEATS_DAYS` | 7 | |
| `retention_logs_days` | `NEXORA_RETENTION_LOGS_DAYS` | 14 | |
| `retention_tasks_days` | `NEXORA_RETENTION_TASKS_DAYS` | 90 | |
| `join_token` | `NEXORA_AUTH_JOIN_TOKEN` | none (required) | |
| `operator_token` | `NEXORA_AUTH_OPERATOR_TOKEN` | none (required) | |

The required Phase 2 variables are listed in `.env.example`. Settings for the future scheduler loop are design-only.

## Failure scenarios

| ID | Scenario | Detection | System behavior | Verified by |
|----|----------|-----------|-----------------|-------------|
| F-01 | Agent loses network briefly (< 45 s) | None needed | Agent retries with backoff; liveness unaffected; tasks continue | IT-AG-06 |
| F-02 | Node unreachable for 45 s to 120 s, then returns | Liveness sweeper | Node `offline`; `assigned` tasks requeued; `running` tasks untouched; on return node goes `busy` and the tasks continue | E2E-09, AC-FAIL-01 |
| F-03 | Node unreachable beyond the grace, `max_attempts = 1` | Task sweeper | Task `failed` with `lost` | E2E-10, AC-FAIL-02 |
| F-04 | Same, `max_attempts > 1` | Task sweeper | Task `queued` again, runs on another node | E2E-11, AC-FAIL-03 |
| F-05 | Lost node returns after its task was requeued | Reconciliation | Heartbeat response lists the stale task in `stop_tasks`; reports from the old attempt get `409 STALE_ATTEMPT` | IT-AG-09, AC-FAIL-04 |
| F-06 | Agent restarts, container still running | Agent reconcile | Agent finds labeled containers, resumes tracking, reports in `active_tasks`; no loss | IT-AG-07 |
| F-07 | Agent restarts, container gone | Missed `active_tasks` | Loss policy after 2 heartbeats | IT-AG-07, AC-FAIL-07 |
| F-08 | Coordinator restarts | Agent request errors | Agents back off and retry; state is in PostgreSQL; workers resume | IT-AG-08, AC-FAIL-06 |
| F-09 | Redis flushed or down | Redis errors | No node falsely offline; degraded health; heartbeats still accepted | IT-REDIS-02, IT-REDIS-03 |
| F-10 | PostgreSQL down | Query errors | API returns `503`; health `unavailable`; agents retry; no partial transitions (transactions) | IT-API-09 |
| F-11 | Duplicate or reordered heartbeats or reports | Sequence and attempt checks | No-ops or idempotent success | UT-HB-02, AC-HB-03 |
| F-12 | Two schedulers active | Advisory lock | One runs; if both somehow ran, node row lock and compare-and-set prevent double assignment | IT-DB-07, IT-DB-08 |
| F-13 | Docker daemon stops on a node | Heartbeat `docker_available = false` | Node excluded from scheduling; running containers reported by Docker state | IT-AG-10 |
| F-14 | Container killed for memory | Agent result | `failed` with `oom_killed` | IT-AG-05 |
| F-15 | Task exceeds `timeout_seconds` | Agent timer; coordinator backstop | `failed` with `timeout` | IT-AG-05, UT-TASK-11 |
| F-16 | Image cannot be pulled | Agent result from `assigned` | `failed` with `image_pull_failed` | AC-EXE-08 |
| F-17 | Log flood from a task | Per-task caps | Excess dropped, `truncated`, one system marker | UT-LOG-04 |
| F-18 | Agent clock skew | Not trusted | Coordinator time used for all decisions; agent time shown only as `logged_at` | UT-HB-01 |
| F-19 | Machine reinstalled, agent state lost | Registration with existing `machine_id` | Same node identity, new token, old tasks reconciled | AC-REG-02 |
| F-20 | Stolen or leaked node token | Operational | Re-register the machine (rotates token) | AC-REG-02 |

## Observability hooks

Log events (structlog; see [observability standards](../observability/standards.md)):
`node.registered`, `node.reregistered`, `node.status_changed`, `heartbeat.rejected`, `task.created`,
`task.transitioned`, `task.placement_failed`, `scheduler.tick_completed`, `logs.truncated`,
`worker.lock_acquired`, `worker.lock_lost`, `retention.deleted`. Every API log line carries the
`correlation_id` (from `X-Correlation-Id`, generated if absent) and, where known, `node_id` and `task_id`.

Metrics (names per standards): `nexora_coordinator_nodes` by status, `nexora_coordinator_tasks` by
status, `nexora_coordinator_heartbeat_age_seconds` histogram, `nexora_coordinator_placement_duration_seconds`,
`nexora_coordinator_placements_total` by outcome, `nexora_coordinator_log_entries_dropped_total`.
Metrics storage remains an open decision (R-06).

## Capacity sanity check

At the design envelope of 50 nodes: 10 heartbeats per second to Redis, about 1.7 PostgreSQL writes per second
for sampled heartbeats; scheduler tick reads at most 100 queued tasks and 50 node snapshots. Comfortably
within a single PostgreSQL and a single coordinator process.
