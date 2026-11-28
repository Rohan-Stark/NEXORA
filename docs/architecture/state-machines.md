# State machines

All transitions are performed by the owning service as a single compare-and-set statement
(`UPDATE ... WHERE id = :id AND status = :expected`) inside one database transaction that also appends the
`task_events` row. A transition not listed here is illegal and is rejected with `INVALID_STATE_TRANSITION`.

## Node

The prompt's example included `REGISTERING`. It is dropped: registration is a single atomic request
that either creates an authenticated node or fails, so no observable intermediate state exists (DM-0015).

```mermaid
stateDiagram-v2
    [*] --> online: register
    online --> busy: first active task assigned
    busy --> online: last active task ended or requeued
    online --> offline: liveness lapsed
    busy --> offline: liveness lapsed
    offline --> online: heartbeat or re-register, no active tasks
    offline --> busy: heartbeat or re-register, active tasks exist
```

| From | To | Trigger | Owner | Guard | Side effects |
|------|----|---------|-------|-------|--------------|
| (none) | `online` | `POST /nodes/register` for an unknown `machine_id` | Node Service | Valid join token and payload | Row created; `last_seen_at = now`; node token issued |
| `online` | `busy` | Task `queued -> assigned` on this node | Node Service via Task Service (same transaction) | Active task count becomes 1 | `status_changed_at` set |
| `busy` | `online` | Active task count becomes 0 | Same | | |
| `online`, `busy` | `offline` | Liveness sweeper: no heartbeat for `offline_after_seconds` in Redis and PostgreSQL | Heartbeat Service via Node Service | Both liveness sources stale (DM-0017) | `status_changed_at` anchors the loss grace; `assigned` tasks on the node are requeued |
| `offline` | `online` / `busy` | Valid heartbeat or re-registration | Node Service | `busy` if active tasks exist | Tasks still `running` here continue |
| any | same | Re-registration of an existing `machine_id` | Node Service | | Metadata updated, token rotated, no state change |

Invariant (tested): for every non-offline node, `status = busy` if and only if the node has at least one
task in `assigned` or `running`.

`docker_available = false` is not a state; it is a condition that excludes the node from scheduling
while it stays `online` or `busy`.

## Task

```mermaid
stateDiagram-v2
    [*] --> created: POST /tasks
    created --> queued: admitted
    queued --> assigned: placed
    assigned --> running: agent started
    assigned --> queued: node lost or assignment timeout
    assigned --> failed: start failure
    running --> success: exit code 0
    running --> failed: non-zero exit, oom, timeout, lost with no budget
    running --> queued: lost with budget left
    success --> [*]
    failed --> [*]
```

| From | To | Trigger | Actor | Guard | Effects and `reason` code |
|------|----|---------|-------|-------|---------------------------|
| (none) | `created` | `POST /tasks` | Task Service | Valid request; idempotency check | Row and event `submitted` |
| `created` | `queued` | Same transaction | Task Service | | Event `enqueued`. `created` is therefore never visible to API readers; it exists so submission and admission are separate recorded steps and a future admission step can be inserted without a schema change |
| `queued` | `assigned` | Scheduler commit | Scheduler Service | Node `online` or `busy`, `docker_available`, node row locked, free allocatable resources cover the request | `attempt += 1`; `assigned_node_id` set; `placement` stored; node becomes `busy`; event `placed` |
| `assigned` | `running` | `POST /tasks/{id}/started` | Agent | `attempt` equals current; caller is `assigned_node_id` | `run_count += 1`; `started_at = now`; event `started` |
| `assigned` | `queued` | Node `offline`, or `assignment_timeout_seconds` elapsed | Task Service (sweeper) | | `assigned_node_id = null`; `attempt` kept so a late agent is fenced; event `node_lost` or `assignment_timeout`. Does not consume `max_attempts` because the task never ran |
| `assigned` | `failed` | `POST /tasks/{id}/result` with `image_pull_failed` or `start_failed` | Agent | `attempt` current | Result row; `completed_at`; event `failed` |
| `running` | `success` | `POST /tasks/{id}/result` with `exited` and `exit_code = 0` | Agent | `attempt` current | Result row (`success = true`); `completed_at`; node released |
| `running` | `failed` | `result` with `exited` and non-zero code, `oom_killed` or `timeout` | Agent | `attempt` current | Result row; `completed_at`; node released |
| `running` | `failed` | Run exceeded `timeout_seconds + run_timeout_grace_seconds` while its node is alive | Task Service (sweeper) | No result received | Result row `timeout`; node told to stop the container via `stop_tasks` |
| `running` | `queued` | Loss: node `offline` longer than `node_lost_grace_seconds`, or agent omitted the task from `active_tasks` for `agent_lost_missed_heartbeats` consecutive heartbeats | Task Service (sweeper) | `run_count < max_attempts` | `assigned_node_id = null`; event `node_lost` or `agent_lost_task` |
| `running` | `failed` | Same loss condition | Task Service (sweeper) | `run_count >= max_attempts` | Result row `lost`; event `node_lost` or `agent_lost_task` |

Terminal states: `success`, `failed`. No transition leaves a terminal state; a new run is a new task.

Delivery semantics (DM-0016):

- **At-most-once by default.** `max_attempts = 1` means a task that was running when its node was lost fails
  with `lost` rather than running a second time.
- **At-least-once by opt-in.** `max_attempts > 1` allows re-running after loss; tasks must tolerate re-execution.
- **Fencing.** Every agent report carries `attempt`. Reports for an attempt that is no longer current are
  rejected with `STALE_ATTEMPT`, and the agent is told to stop the stale container via `stop_tasks`.
- **Idempotent reports.** Repeating a `started` or `result` report for the current attempt after it was
  accepted returns success without changing state.
- **Cancellation is out of scope for the MVP.** Adding `cancelled` later is an additive change (new
  state, new endpoint) that does not alter the table above.

## Event reason codes

`submitted`, `enqueued`, `placed`, `started`, `completed`, `failed`, `node_lost`, `agent_lost_task`,
`assignment_timeout`, `run_timeout`. Every transition appends one `task_events` row with `from_status`,
`to_status`, `attempt`, `node_id`, `reason` and optional `detail`.

## Illegal transition handling

| Situation | Response |
|-----------|----------|
| Agent reports `started` or `result` for a task not in the expected source state | `409 INVALID_STATE_TRANSITION` (except exact repeats, which succeed) |
| Report whose `attempt` is not the task's current attempt, or for a task that was requeued after the report's attempt was assigned | `409 STALE_ATTEMPT` |
| Report with the current `attempt` from a node that is not `assigned_node_id` | `403 FORBIDDEN` |
