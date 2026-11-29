# Architecture walkthrough

A guided tour for an interview or design review. Each stop says what to show, what to say, and the question it
invites. Allow about 15 minutes; the five-minute version is stops 1, 3, 5 and 7.

## 1. The picture

```mermaid
flowchart LR
    UI["Dashboard"] -- "proxy: token stays on server" --> API
    subgraph Coordinator
        API["FastAPI API"] --- SCH["Scheduler loop"]
        API --- FO["Failover + liveness sweeper"]
    end
    API --- PG[("PostgreSQL")]
    API --- RD[("Redis")]
    AG["Agent on each machine"] -- "outbound HTTP only" --> API
    AG --> DK[["Docker containers"]]
```

**Say:** one coordinator, many agents, one dashboard. PostgreSQL is the source of truth; Redis only holds the latest
heartbeat per node and can vanish without losing data. Agents dial out, so a laptop behind NAT is a first-class node.
**Invites:** "why not push work to agents?" (no inbound ports, no per-node addressing; work rides the heartbeat response).

## 2. A node joins

The agent discovers its hardware (cores, RAM, GPU, Docker, OS), derives a stable machine id, and calls
`POST /nodes/register` with the join token. The coordinator returns a node token (stored hashed) and the heartbeat
interval. Re-registering the same machine rotates its token instead of creating a duplicate.
**Show:** Nodes page. **Invites:** identity, token handling, what happens on reinstall.

## 3. Heartbeats are the pulse and the delivery channel

Every few seconds the agent posts CPU, RAM, GPU and disk usage plus the tasks it believes it is running. The coordinator
writes the latest sample to Redis, persists a sample to PostgreSQL at most once per interval, reconciles the agent's task
list with its own (a task the agent forgot is *lost*; one the agent should stop gets a stop order) and returns new
assignments. **Invites:** the cost of a heartbeat (it is one PostgreSQL transaction, the main scaling limit, see the
[heartbeat benchmark](../testing/benchmark-reports.md)).

## 4. Submitting and scheduling a task

`POST /tasks` validates and stores a task as `queued` (idempotent with a key). The scheduler loop, guarded by a
PostgreSQL advisory lock so only one coordinator schedules, takes queued tasks by priority then age, builds a snapshot of
every node (facts, reservations, newest load) and runs the placement engine:

1. **Hard filters** remove nodes that cannot run the task: offline, OS mismatch, not enough CPU or RAM after
   reservations, no GPU or wrong model, no Docker, overloaded, or recently failed this task.
2. **Weighted scoring** ranks the rest (CPU 30, RAM 30, GPU 25, health 10, recent failures 5; `spread` or `pack`).
3. **Selection** is deterministic; the decision and its full explanation are stored in `placement_history`.

**Show:** Scheduler page, one explanation. **Invites:** "why not a smarter algorithm?" Explainability and determinism
were the goal; the engine is a pure function that costs about 80 microseconds per node.

## 5. Execution

The agent receives the assignment in a heartbeat response and hands it to the execution plane: image allow-list and pull
policy, a hardened container (no network, read-only root, non-root, capabilities dropped, limits), live log capture
(chunked, sequenced, reconnecting), a timeout, a watchdog, guaranteed cleanup, then a structured result with a failure
category and retry advice. The coordinator owns retries. **Show:** task detail with logs. **Invites:** container
escape, what "done" means when the agent dies mid-run.

## 6. Failover

If a node goes silent, the failover manager moves its `assigned` tasks back to the queue at once and its `running`
tasks after a grace period, recording a `failover_triggered` event; the scheduler places them again, excluding the node
they came from. Attempts are numbered, so a late report from the dead node is fenced out (`STALE_ATTEMPT`) and a task is
never counted twice. **Show:** the failover e2e test, or `tests/e2e/failover_flow`. **Invites:** exactly-once, split brain.

## 7. The console

A Next.js app whose browser only talks to its own origin; a route handler adds the operator token on the server and
allow-lists console operations. Every response is validated with Zod; polling every five seconds; each state
(loading, empty, error, stale) is explicit. **Invites:** why no login yet (single trusted operator; v2).

## 8. What is not there, on purpose

No Kubernetes, no multi-tenancy, no authentication, no gRPC, no marketplace: the MVP proves the hard part (placing and
running work across unlike machines, and explaining it). See the [roadmap](../product/roadmap.md) and the
[architecture review](../architecture-review.md) for the honest list of limits.

## Where to look in the code

| Topic | File |
|-------|------|
| Placement engine | `coordinator/services/scheduler/placement_engine.py`, `filters/`, `scoring_engine.py`, `selectors/` |
| Scheduling loop and queue | `coordinator/services/scheduler/scheduler_service.py` |
| Failover | `coordinator/services/scheduler/failover_manager.py`, `coordinator/services/liveness.py` |
| Heartbeat intake | `coordinator/services/heartbeat_service.py` |
| Agent runtime | `agent/runtime/manager.py`, `agent/heartbeat/service.py` |
| Execution plane | `agent/execution/` |
| Dashboard proxy and data layer | `dashboard/src/lib/proxy.ts`, `dashboard/src/services/api.ts` |
