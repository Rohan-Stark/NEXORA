# Scheduler

The chapter view of scheduling. Each linked page goes deeper; this page is the one to read first.

## Job

Decide which node runs each queued task, record why, and keep the decision correct when the world changes (a node
dies, a task finishes, a heartbeat shows more load). Placement is **explainable and deterministic**: the same cluster
state and the same task always give the same answer, and the answer comes with a stored explanation.

## Pipeline

```mermaid
flowchart LR
    Q["Queued tasks<br/>priority, then age"] --> S["Snapshot of every node<br/>facts + reservations + latest load"]
    S --> F["Hard filters<br/>(reject with a reason)"]
    F --> R["Weighted scoring<br/>of the survivors"]
    R --> P["Selection<br/>(spread or pack)"]
    P --> C["Commit: assign + record<br/>placement_history"]
```

| Stage | Behaviour | Detail |
|-------|-----------|--------|
| Queue | Highest `priority` first, oldest first within a priority; batch per cycle (`NEXORA_SCHEDULER_BATCH_SIZE`, default 50, every 2 s) | [DM-0045](../decisions/index.md) |
| Leader | A PostgreSQL advisory lock makes exactly one coordinator schedule | [scheduler design](scheduler-design.md) |
| Filters | Node online and not overloaded, OS, enough CPU and RAM after reservations (90 % of capacity is allocatable), GPU present and model match, container runtime, not recently failed for this task | [placement engine](placement-engine.md) |
| Scoring | CPU 30, RAM 30, GPU 25, health 10, recent failures 5, with a penalty for wasting a GPU node on CPU-only work | [DM-0035](../decisions/index.md) |
| Selection | `spread` (default) prefers the emptiest node; `pack` prefers the fullest; ties break deterministically | [placement engine](placement-engine.md) |
| Commit | One transaction assigns the task, reserves the resources and stores the explanation | [API](../api/scheduler.md) |

## Explanations

For every task the scheduler stores, per node: whether it was feasible, which filter rejected it (with a plain-language
reason such as `insufficient_memory`), its score per factor and the final rank. The Scheduler page and
`GET /scheduler/explanations/{task_id}` show this. A task that cannot be placed stays `queued` with the reasons
recorded, so "why is my task not running?" always has an answer.

## Failure handling

The [failover manager](failover-strategy.md) returns work from unhealthy nodes to the queue (assigned tasks at once,
running tasks after a grace period) and excludes the failed node for a window. Attempt numbers keep a late report from
a dead node from counting twice.

## Measured behaviour

| Quantity | Result (small, loaded machine) |
|----------|-------------------------------|
| Placement algorithm alone | 60–80 microseconds per node (0.6 ms for 10 nodes, 34 ms for 500) |
| One placement end to end (read, decide, commit) | about 10 ms |
| Throughput under burst | 10–12 tasks/s; 4 tasks/s with a 5 000-task backlog (not yet profiled) |

See the [scheduler benchmark](../testing/benchmark-reports.md) for the method, charts and the bottleneck analysis.
With defaults (batch 50 every 2 s) the loop is capped at about 25 placements per second; the benchmark used a batch of 500
every 0.5 s to measure the true ceiling.

## Limits worth knowing

No preemption or aging (a stream of high-priority work can starve low priority), no gang or topology-aware placement,
hand-set weights, and placement is serial. These are deliberate for v1; see the [architecture review](../architecture-review.md).
