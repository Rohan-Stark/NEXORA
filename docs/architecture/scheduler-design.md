# Scheduler design

Status: implemented (Phase 4). Decisions: DM-0019 (the original design), DM-0033 to DM-0037.
Related: [Placement engine](placement-engine.md), [Failover strategy](failover-strategy.md),
[Scheduler API](../api/scheduler.md). Code: `coordinator/services/scheduler/`.

## Architecture

The scheduler has two parts with different rules.

| Part | Responsibility | I/O |
|------|----------------|-----|
| **Placement engine** (`DefaultPlacementEngine`) | Pure: `decide(request, node_snapshots, policy) -> PlacementResult` (filter, score, select, explain) | None. Deterministic, unit-testable with plain values |
| **Scheduler service** (`SchedulerService`) | Loop: take leadership, run failover, read queue and snapshots, call the engine, commit, record history | PostgreSQL, Redis (live metrics) through the existing services |

```mermaid
flowchart LR
    Q[Queued tasks, oldest first] --> L[SchedulerService.run_once]
    F[FailoverManager] --> L
    S[Node snapshots: PG + Redis] --> L
    L --> E[PlacementEngine]
    E --> FC[FilterChain] --> SC[ScoringEngine] --> SEL[Selector] --> X[ExplainabilityEngine]
    X --> E
    E -->|decision + explanation| L
    L -->|TaskService.assign under node lock| T[(tasks, placement_history, scheduler_events)]
```

Package layout (everything lives in `services/scheduler/`):

| Module | Role |
|--------|------|
| `models.py`, `contracts.py`, `enums.py` | Value objects, abstract contracts, rejection and failover codes |
| `filters/` | One class per hard constraint (`NodeHealthFilter`, `OSFilter`, `CPUFilter`, `RAMFilter`, `GPUFilter`, `TagFilter`, plus runtime, overload and exclusion) and `FilterChain` |
| `scoring_engine.py` | Weighted 0 to 100 score with a per-component breakdown |
| `selectors/` | `HighestScoreSelector` with deterministic tie-breaks |
| `placement_engine.py` | Wires the above; also times each stage |
| `explainability_engine.py` | `PlacementExplanation`: reasons, per-node filter decisions and scores |
| `failover_manager.py` | Detects unhealthy nodes and returns their tasks to the queue |
| `scheduler_service.py` | The loop, snapshots, commit, history, metrics, structured logs |
| `metrics.py` | In-process counters at `GET /scheduler/metrics` |

## Inputs

Task requirement (`TaskRequirement`): `cpu_cores`, `memory_mib`, `gpu`, `gpu_model`, `os_type`, plus `tags`,
`priority` and `estimated_runtime_seconds`. Task `priority` (0 to 100) orders the queue: the scheduler reads
queued tasks by `priority DESC, created_at, id` (DM-0045). Tags and estimated runtime are validated and carried
in decisions but not enforced: nodes report no tags (DM-0037).

Node snapshot (`NodeSnapshot`): static facts (OS, cores, RAM, GPU, Docker), reservations from active tasks,
measured load from the latest heartbeat (CPU, RAM, GPU percent), running and pending task counts, heartbeat
age, registration time and the number of recent failovers off the node.

Reservations come from task requests, not measured usage, so placement is predictable and does not oscillate
with momentary load. Measured RAM is used only as an additional "free right now" check.

## Filters

All filters run for every node (no short circuit) so an explanation lists every reason a node was rejected.

| Filter | Rejection codes |
|--------|-----------------|
| NodeHealthFilter | `node_offline`, `heartbeat_stale` (older than `failover_heartbeat_timeout_seconds`) |
| ContainerRuntimeFilter | `docker_unavailable` (while `scheduler_require_container_runtime` is on, the default since DM-0044) |
| OSFilter | `os_mismatch` |
| CPUFilter | `insufficient_cpu` (allocatable 90 % minus reservations) |
| RAMFilter | `insufficient_memory` (allocatable minus reservations, and free right now) |
| GPUFilter | `gpu_required`, `gpu_busy`, `gpu_model_mismatch` |
| TagFilter | `tag_mismatch` |
| OverloadFilter | `node_overloaded` (CPU or RAM at or above 95 %) |
| ExclusionFilter | `recently_failed` (the task failed over from this node within `failover_exclusion_seconds`) |

The hard-constraint filters agree exactly with the commit-time check in `TaskService.assign`
(`domain.capacity.placement_violations`); a parameterised test compares them on a grid of nodes and tasks.

## Scoring

See [Placement engine](placement-engine.md). Default weights: CPU 30, RAM 30, GPU 25, health 10, failures 5;
configurable through `NEXORA_SCHEDULER_WEIGHT_*` and normalised, so only ratios matter.

## Commit and concurrency

1. `run_once` takes the advisory lock `0x44564D04` (one scheduler leader per database).
2. `FailoverManager` runs (throttled by `failover_interval_seconds`).
3. Queued tasks are placed oldest first per owner scope; each placement updates an in-cycle copy of the node
   snapshot so one cycle spreads work instead of piling it on the best node.
4. `TaskService.assign` re-validates the constraints under the node lock (node lock before task lock,
   DM-0022) and writes the task, `placement_history` and `scheduler_events` in one transaction. A lost race
   raises a conflict, the snapshots are re-read and the task is retried next cycle.
5. Unschedulable decisions are stored only when their signature (summary plus per-node rejections) changes,
   so an idle queue does not grow the history table every two seconds.

## Constraints and limitations

- One GPU per node is exclusive to one task; fractional GPU is not modelled.
- Tags and estimated runtime are accepted but not enforced (DM-0037). Priority orders the queue but never
  preempts a running task and is not aged, so a steady stream of high-priority tasks can starve low ones (DM-0045).
- Tasks run in Docker containers (Phase 5), so the container-runtime filter is on by default (DM-0044).
- No preemption, no gang scheduling, no learned placement.
