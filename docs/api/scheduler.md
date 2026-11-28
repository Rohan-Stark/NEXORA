# Scheduler API

Operator-authenticated (`Authorization: Bearer <operator token>`). Errors use the coordinator's standard
envelope (`{"error": {"code", "message", ...}}`). Design: [Scheduler design](../architecture/scheduler-design.md).

| Method and path | Purpose |
|-----------------|---------|
| `POST /scheduler/evaluate` | Dry run: filter, score and select for a hypothetical task. Nothing is stored or assigned |
| `GET /scheduler/explanations/{task_id}` | Latest stored decision for a task, with per-node filter results and scores |
| `GET /scheduler/history` | Placement decisions, newest first; filters `task_id`, `node_id`, `outcome`; keyset pagination |
| `GET /scheduler/metrics` | In-process counters (see below) |

## `POST /scheduler/evaluate`

Request (all fields optional):

```json
{
  "cpu_cores": 2.0,
  "memory_mib": 4096,
  "gpu": true,
  "gpu_model": "RTX 4090",
  "os_type": "linux",
  "tags": ["high-memory"],
  "priority": 0,
  "estimated_runtime_seconds": 600,
  "strategy": "pack"
}
```

`gpu_model` requires `gpu: true`. Invalid input returns `422`.

Response `200`:

```json
{
  "outcome": "placed",
  "selected_node_id": "5b0c...",
  "selected_hostname": "gpu-node",
  "score": 91.2,
  "strategy": "spread",
  "summary": "placed on gpu-node: best score 91.2 of 1 feasible node(s)",
  "evaluated_count": 2,
  "candidate_count": 1,
  "duration_ms": 0.4,
  "scheduler_version": "1.0.0",
  "candidates": [
    {
      "node_id": "5b0c...", "hostname": "gpu-node", "accepted": true, "score": 91.2, "rejections": [],
      "filters": [{"name": "node_health", "passed": true, "codes": [], "detail": ""}],
      "components": [{"name": "cpu", "value": 72.0, "weight": 0.3, "weighted": 21.6, "detail": "CPU 28% used ..."}]
    },
    {"node_id": "9d1e...", "hostname": "cpu-node", "accepted": false, "score": null, "rejections": ["gpu_required"], "filters": [], "components": []}
  ],
  "explanation": {"format": 1, "outcome": "placed", "reasons": ["GPU available (RTX 4090)", "..."], "weights": {"cpu": 0.3}, "truncated": false}
}
```

## `GET /scheduler/explanations/{task_id}`

Returns `task_id`, `decision_id`, `attempt`, `outcome`, `trigger`, `selected_node_id`, `selected_hostname`,
`score`, `strategy`, `reason`, `scheduler_version`, `decided_at`, `filter_decisions` (per node: accepted,
rejection codes, each filter's result), `scores` (per feasible node with components) and the full
`explanation` document. `404 EXPLANATION_NOT_FOUND` until the scheduler has decided; `404 TASK_NOT_FOUND`
for an unknown task.

## `GET /scheduler/history`

Query: `task_id`, `node_id`, `outcome` (`placed` or `unschedulable`), `limit` (default and maximum as for
other lists), `cursor`. Returns `{"items": [...], "next_cursor": ...}`. Items carry `id`, `task_id`,
`node_id`, `node_hostname`, `attempt`, `outcome`, `trigger`, `score`, `strategy`, `reason`,
`candidate_count`, `scheduler_version`, `decided_at`. An invalid cursor returns `422`.

## `GET /scheduler/metrics`

| Field | Meaning |
|-------|---------|
| `scheduler_requests_total` | `{total, by_operation}` (`schedule`, `reschedule`, `evaluate`) |
| `scheduler_success_total`, `scheduler_failure_total` | Placements committed / tasks found unschedulable |
| `node_filter_count` | Nodes filtered out: `{total, by_code, by_filter}` |
| `placement_duration` | `{count, sum_seconds, avg_seconds, max_seconds, p50_seconds, p95_seconds}` over the last 2048 decisions |
| `reschedule_count` | Reschedules after a failover or manual request |
| `candidate_count` | Feasible candidates per decision: observations, total, last |

Counters are per process and reset on restart.

## Structured logs

`scheduler_started`, `candidate_filtering`, `candidate_scoring`, `placement_selected`, `placement_failed`,
`task_reassigned` (plus `candidate_evaluation` for dry runs). Each carries `task_id` and `decision_id`
where applicable and the request's correlation id. Repeated identical unschedulable decisions log at debug
level to keep the queue quiet.

## Related behaviour

A task response's `placement` field holds the latest decision summary. While a task is being moved off a
failed node its `status` is `queued` with `status_reason` `reassigning`.
