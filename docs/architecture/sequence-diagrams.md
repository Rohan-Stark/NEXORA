# Sequence diagrams

Status: Phase 1 design, pending G1. Participants: Operator (via dashboard), Agent, API (coordinator HTTP
layer), the coordinator services, PostgreSQL (PG), Redis, Docker. Every agent-to-coordinator arrow is an
outbound request by the agent (DM-0013).

## 1. Node registration

```mermaid
sequenceDiagram
    participant A as Agent
    participant API as API
    participant NS as Node Service
    participant PG as PostgreSQL
    A->>A: Measure CPU, RAM, GPU, OS, Docker
    A->>API: POST /nodes/register (join token, NodeRegisterRequest)
    API->>API: Authenticate join token, validate payload
    API->>NS: register(payload, scope)
    NS->>PG: INSERT nodes ON CONFLICT (scope, machine_id) DO UPDATE
    Note over NS,PG: new row: status online, token hash stored.<br/>existing row: metadata updated, token hash rotated
    PG-->>NS: node row
    NS-->>API: node, new node_token
    API-->>A: 201 (new) or 200 (existing): node, node_token, config
    A->>A: Persist node_id and node_token locally, start heartbeat loop
```

Failure branches: invalid join token returns `401` with nothing written; invalid payload returns `422`;
PostgreSQL down returns `503` and the agent retries with exponential backoff and jitter.

## 2. Heartbeat flow

```mermaid
sequenceDiagram
    participant A as Agent
    participant API as API
    participant HS as Heartbeat Service
    participant RD as Redis
    participant PG as PostgreSQL
    participant TS as Task Service
    loop every heartbeat_interval_seconds with jitter
        A->>A: Sample CPU, RAM, GPU, disk and list active tasks
        A->>API: POST /nodes/heartbeat (node token, HeartbeatRequest)
        API->>HS: process(node, request)
        HS->>RD: read live hash (sequence, persisted_at)
        alt sequence is newer
            HS->>RD: write live hash, refresh TTL
            opt persisted_at older than 30 s, or state changed
                HS->>PG: INSERT heartbeats and UPDATE nodes.last_seen_at
                HS->>RD: set persisted_at
            end
            opt node was offline
                HS->>PG: node offline to online or busy
            end
        else duplicate or old
            HS->>HS: ignore metrics
        end
        HS->>TS: reconcile(node, active_tasks)
        TS->>PG: read tasks assigned or running on node
        TS-->>HS: assignments, stop_tasks, loss candidates
        HS-->>API: HeartbeatResponse
        API-->>A: 200 assignments, stop_tasks, node_status
    end
```

## 3. Task submission

```mermaid
sequenceDiagram
    participant O as Operator
    participant API as API
    participant TS as Task Service
    participant PG as PostgreSQL
    participant SCH as Scheduler loop
    O->>API: POST /tasks (operator token, optional Idempotency-Key, TaskCreateRequest)
    API->>API: Authenticate, validate
    API->>TS: create(request, scope)
    TS->>PG: BEGIN
    TS->>PG: lookup idempotency key (scope, key)
    alt key exists, same hash
        TS-->>API: existing task
        API-->>O: 200 TaskDetail
    else key exists, different hash
        TS-->>API: IDEMPOTENCY_KEY_REUSED
        API-->>O: 409
    else new
        TS->>PG: INSERT tasks status created
        TS->>PG: INSERT task_events submitted
        TS->>PG: UPDATE tasks created to queued
        TS->>PG: INSERT task_events enqueued
        TS->>PG: COMMIT
        TS-)SCH: wake up
        TS-->>API: task
        API-->>O: 201 TaskDetail status queued
    end
```

## 4. Task assignment

```mermaid
sequenceDiagram
    participant SCH as Scheduler Service
    participant ENG as Placement engine
    participant NS as Node Service
    participant TS as Task Service
    participant PG as PostgreSQL
    participant A as Agent
    SCH->>PG: pg_try_advisory_lock (scheduler)
    SCH->>TS: queued tasks, oldest first, limit 100
    SCH->>NS: node snapshots
    loop each queued task
        SCH->>ENG: decide(task, snapshots, policy)
        ENG-->>SCH: PlacementDecision
        alt placed
            SCH->>TS: assign(task, node, decision)
            TS->>PG: BEGIN
            TS->>PG: SELECT node FOR UPDATE
            TS->>PG: recompute reserved resources, re-validate
            TS->>PG: UPDATE tasks queued to assigned (compare and set), attempt + 1
            TS->>NS: refresh_activity(node) in same transaction
            TS->>PG: INSERT task_events placed (decision snapshot)
            TS->>PG: COMMIT
        else unschedulable
            SCH->>TS: record_unschedulable(task, decision)
        end
    end
    Note over SCH,A: Delivery: the next heartbeat response from the node
    A->>TS: POST /nodes/heartbeat
    TS-->>A: assignments contains the task
```

## 5. Task execution

```mermaid
sequenceDiagram
    participant A as Agent
    participant D as Docker
    participant API as API
    participant TS as Task Service
    participant LS as Log Service
    A->>A: Receive assignment (task_id, attempt) in heartbeat response and deduplicate
    A->>D: pull image
    alt pull fails
        A->>API: POST /tasks/{id}/result (image_pull_failed)
        API->>TS: finish(task, attempt, result)
        Note right of TS: assigned to failed
    else pulled
        A->>D: create container (labels, cpu and memory limits, non-root, no privileged)
        A->>D: start container
        A->>API: POST /tasks/{id}/started (attempt, container_id)
        API->>TS: start(task, attempt)
        Note right of TS: assigned to running, run_count + 1
        par stream output
            D-->>A: stdout and stderr lines
            A->>A: Assign seq, batch up to 500 entries
            A->>API: POST /tasks/{id}/logs (attempt, entries)
            API->>LS: ingest(batch)
            LS-->>A: accepted, duplicates, truncated
        and enforce timeout
            A->>A: Timer at timeout_seconds
        end
    end
```

## 6. Task completion

```mermaid
sequenceDiagram
    participant D as Docker
    participant A as Agent
    participant API as API
    participant TS as Task Service
    participant PG as PostgreSQL
    participant O as Operator
    D-->>A: container exited (exit code, OOM flag)
    A->>API: POST /tasks/{id}/logs (final batch)
    A->>API: POST /tasks/{id}/result (attempt, termination_reason, exit_code, duration_seconds)
    API->>TS: finish(task, attempt, result)
    TS->>PG: BEGIN
    TS->>PG: UPDATE tasks running to success or failed (compare and set), completed_at
    TS->>PG: INSERT execution_results (output_location /tasks/{id}/logs)
    TS->>PG: INSERT task_events completed or failed
    TS->>PG: refresh node activity: busy to online if no other active task
    TS->>PG: COMMIT
    API-->>A: 200 status
    A->>D: remove container
    O->>API: GET /tasks/{id}
    API-->>O: TaskDetail with result
```

## 7. Failure scenario: node disconnect during execution

### 7a. Node returns within the grace period

```mermaid
sequenceDiagram
    participant A as Agent
    participant D as Docker
    participant SW as Liveness sweeper
    participant TS as Task Service
    participant PG as PostgreSQL
    participant API as API
    Note over A,D: Task running in container, network to coordinator drops
    D-->>A: container keeps running, agent buffers logs and retries with backoff
    SW->>PG: node last_seen_at older than 45 s, Redis key expired
    SW->>PG: node busy to offline (status_changed_at = now)
    Note over TS: running tasks are not touched during the 120 s grace
    A->>API: POST /nodes/heartbeat (active_tasks includes the task)
    API->>PG: node offline to busy
    API-->>A: 200, no stop order
    A->>API: POST /tasks/{id}/logs (buffered entries)
    A->>API: POST /tasks/{id}/result (success)
```

### 7b. Node does not return; no retry budget (`max_attempts = 1`)

```mermaid
sequenceDiagram
    participant SW as Task sweeper
    participant PG as PostgreSQL
    Note over SW,PG: node offline for more than node_lost_grace_seconds (120 s)
    SW->>PG: BEGIN
    SW->>PG: UPDATE tasks running to failed (compare and set), run_count 1 >= max_attempts 1
    SW->>PG: INSERT execution_results (lost, exit_code null)
    SW->>PG: INSERT task_events (node_lost)
    SW->>PG: COMMIT
```

### 7c. Node does not return; retry budget left (`max_attempts > 1`), then the node reappears

```mermaid
sequenceDiagram
    participant SW as Task sweeper
    participant SCH as Scheduler
    participant B as Agent on node B
    participant A as Agent on node A (returns late)
    participant API as API
    participant PG as PostgreSQL
    SW->>PG: UPDATE tasks running to queued, assigned_node_id null (event node_lost)
    SCH->>PG: place task on node B (attempt 2)
    B->>API: heartbeat, receives assignment attempt 2
    B->>API: POST /tasks/{id}/started (attempt 2)
    Note over A: Node A comes back with its container (attempt 1) still running
    A->>API: POST /nodes/heartbeat (active_tasks: task, attempt 1)
    API-->>A: stop_tasks: task, attempt 1, stale_attempt
    A->>A: stop and remove container
    A->>API: POST /tasks/{id}/result (attempt 1)
    API-->>A: 409 STALE_ATTEMPT (ignored by the agent)
```

The fencing by `attempt` ensures the old container cannot overwrite the state or logs of attempt 2.
Side effects the old container already produced outside Nexora cannot be undone, which is why
retry is opt-in (DM-0016).

## 8. Agent restart reconciliation

```mermaid
sequenceDiagram
    participant A as Agent (restarted)
    participant D as Docker
    participant API as API
    participant TS as Task Service
    A->>D: list containers with label nexora.task
    alt container still running
        A->>A: resume tracking and resume log streaming from the persisted log cursor
    else container exited while the agent was down
        A->>API: POST /tasks/{id}/result (from inspected exit state)
    else no container for a task the agent knew about
        A->>A: omit from active_tasks
    end
    A->>API: POST /nodes/heartbeat (new session_id, sequence 0, active_tasks)
    API->>TS: reconcile
    Note over TS: absent running task for 2 heartbeats: agent_lost_task, loss policy applies
```
