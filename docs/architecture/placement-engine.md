# Placement engine

Code: `coordinator/services/scheduler/placement_engine.py`, `scoring_engine.py`, `selectors/`,
`explainability_engine.py`. Decisions: DM-0035.

## Pipeline

```mermaid
flowchart LR
    N[All nodes in scope] --> F[FilterChain]
    F -->|rejected| R[Rejection codes + detail]
    F -->|feasible| S[ScoringEngine]
    S --> P[HighestScoreSelector]
    P --> X[ExplainabilityEngine]
    R --> X
    X --> D[PlacementResult]
```

`DefaultPlacementEngine.decide` is a pure function over `(PlacementRequest, [NodeSnapshot], SchedulingPolicy)`.
It returns the decision (`placed` or `unschedulable`), every evaluation, the selected node, the explanation
and timings for the filter and scoring stages.

## Score

Each component is 0 to 100 (higher is better); the total is the weighted sum of normalised weights, 0 to 100.

| Component | Default weight | Value |
|-----------|---------------:|-------|
| `cpu` | 30 % | `100 - utilisation`, utilisation = max(reserved including this task, measured CPU) as a share of allocatable cores |
| `ram` | 30 % | Same with memory; the detail line reports MiB free |
| `gpu` | 25 % | GPU task: `100 - GPU usage`. Non-GPU task: `100` on a node without a GPU, `100 - gpu_idle_penalty` (60) on one with a GPU, so GPU nodes are kept free for GPU work |
| `health` | 10 % | Heartbeat freshness (100 within 2 x the heartbeat interval, falling linearly to 0 at the stale limit) minus a pressure penalty of up to 40 points once CPU or RAM passes 80 % |
| `failures` | 5 % | `100 - 50 x failovers in the last hour`, floored at 0 |

Consequences, each covered by a unit test: more free CPU or RAM scores higher; larger nodes score higher for
the same task; a GPU task prefers the less busy GPU; a non-GPU task avoids an idle GPU node; stale
heartbeats and recent failures lower the score.

### Strategies

`spread` (default) prefers the least utilised node. `pack` inverts the CPU and RAM components, so the busiest
node that still fits wins, which keeps other nodes free for large tasks.

### Selection and ties

Highest total wins. Ties break on fewer running tasks, then lower measured CPU, then earlier registration, then
node id, so the same inputs always give the same node regardless of input order.

## Configuration

| Setting | Default |
|---------|---------|
| `NEXORA_SCHEDULER_STRATEGY` | `spread` |
| `NEXORA_SCHEDULER_ALLOCATABLE_FRACTION` | `0.9` |
| `NEXORA_SCHEDULER_OVERLOAD_THRESHOLD_PERCENT` | `95` |
| `NEXORA_SCHEDULER_WEIGHT_CPU`, `_RAM`, `_GPU`, `_HEALTH`, `_FAILURES` | `0.30`, `0.30`, `0.25`, `0.10`, `0.05` |
| `NEXORA_SCHEDULER_GPU_IDLE_PENALTY` | `60` |
| `NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME` | `true` (DM-0044; set `false` only for nodes that run the development local engine) |
| `NEXORA_SCHEDULER_INTERVAL_SECONDS` / `_BATCH_SIZE` | `2` / `50` |

At least one weight must be greater than zero (validated at start-up).

## Explainability

Every decision produces a `PlacementExplanation`, stored as JSON in `placement_history.explanation` and
returned by `GET /scheduler/explanations/{task_id}`. It contains the outcome, summary, ordered reasons
("GPU available (RTX 4090)", "CPU 28 % used on 8 cores", "RAM ...", "Placement score 91.0 (spread strategy)",
"Outscored 3 other feasible node(s); runner-up ..."), the weights, and per-node filter decisions and score
components for the best 50 candidates (`truncated` is set beyond that). An unschedulable decision lists why
each node was refused.

## Performance

Decision time is linear in the node count. Measured numbers for 10, 50, 100 and 500 nodes are in
[Benchmarks](../testing/benchmarks.md).
