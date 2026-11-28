# Failover strategy

Code: `coordinator/services/scheduler/failover_manager.py`, `TaskService.failover_task`. Decision: DM-0036.

## What triggers a failover

| Cause | Detected when | Tasks moved |
|-------|---------------|-------------|
| `node_offline` | Node status is `offline` (the liveness sweeper or an operator set it) | `assigned` at once; `running` after the running grace |
| `heartbeat_timeout` | No heartbeat for more than `failover_heartbeat_timeout_seconds` (40) | Same |
| `node_unhealthy` | Container runtime missing while `scheduler_require_container_runtime` is on (the default) | `assigned` only |
| `agent_lost_task` / `execution_failure` / `assignment_timeout` | Reserved for explicit events recorded by the coordinator | per event |
| `manual` | `SchedulerService.reschedule_task` | `assigned` |

A task that has not started (`assigned`) has run nothing, so it moves immediately. A `running` task might still
be executing on a node that only lost its network, so it moves only after `failover_running_grace_seconds`
(120) of silence; the retry budget (`max_attempts`, `failover_max_assignments`) is checked when the move is
committed, so a task cannot bounce forever.

## What happens

```mermaid
sequenceDiagram
    participant FM as FailoverManager
    participant TS as TaskService
    participant SS as SchedulerService
    FM->>TS: failover_task(task, cause)
    TS->>TS: assigned/running -> queued (reason "reassigning"), event failover_triggered
    SS->>SS: next placement excludes the failed node (scheduler_events)
    SS->>TS: assign(task, next-best node)
    TS->>TS: event task_reassigned, placement_history trigger "reschedule"
```

`REASSIGNING` is not a new task state: the task is `queued` with `status_reason` and event reason
`reassigning` until a node is chosen (DM-0036). Nothing is lost: the task row is the same, its history is
kept, and attempt fencing rejects results from the old node.

## Avoiding a flapping node

For `failover_exclusion_seconds` (300) after a failover a task is not placed back on the node it left
(`recently_failed`), and the node's score carries a failure penalty for `failover_failure_window_seconds`
(3600).

## Configuration

| Setting | Default |
|---------|---------|
| `NEXORA_FAILOVER_ENABLED` | `true` |
| `NEXORA_FAILOVER_INTERVAL_SECONDS` | `5` |
| `NEXORA_FAILOVER_HEARTBEAT_TIMEOUT_SECONDS` | `40` (must exceed the liveness floor) |
| `NEXORA_FAILOVER_RUNNING_GRACE_SECONDS` | `120` |
| `NEXORA_FAILOVER_EXCLUSION_SECONDS` | `300` |
| `NEXORA_FAILOVER_FAILURE_WINDOW_SECONDS` | `3600` |
| `NEXORA_FAILOVER_MAX_ASSIGNMENTS` | `3` |
| `NEXORA_FAILOVER_RESCHEDULE_START_FAILURES` | `false` (opt in to reschedule when a node reports a start failure) |

## Limits

- Detection depends on heartbeats; the check interval plus the timeout bound the reaction time
  (about 45 s by default).
- A running task that is moved may have executed partly on the old node; tasks must be idempotent.
- A node that never heartbeats since registration is judged by `last_seen_at`.
