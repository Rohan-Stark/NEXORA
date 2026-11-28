# Execution API

The execution plane reuses the coordinator's existing node-credential endpoints; this phase adds fields to
the result body and to the stored result, not new routes. See [Coordinator](coordinator.md) for the surface and
[API contracts](../architecture/api-contracts.md) for errors and retry semantics.

| Brief's endpoint | Route (node credential) | When the agent calls it |
|------------------|-------------------------|-------------------------|
| Task update | `POST /tasks/{id}/started` | the container is running; body `attempt`, `container_id` (the full container id) |
| Task complete | `POST /tasks/{id}/result` with `termination_reason` `exited` and `exit_code` 0 | the task succeeded |
| Task failed | `POST /tasks/{id}/result` with any other outcome | non-zero exit, timeout, OOM, pull or start failure |
| Logs upload | `POST /tasks/{id}/logs` | batches while the task runs, and after it ends |
| Result upload | `POST /tasks/{id}/result` | once per attempt; retried until acknowledged |

Delivery is eventually consistent: the agent writes the result to its local state file before the first
attempt, retries with backoff through coordinator outages and agent restarts, and the coordinator accepts an
identical repeat as success. A result the coordinator refuses (for example a stale attempt) is dropped.

## `POST /tasks/{id}/result`

Request (new fields are optional; an agent that omits them keeps working):

```json
{
  "attempt": 1,
  "termination_reason": "oom_killed",
  "exit_code": 137,
  "duration_seconds": 2.4,
  "error_message": "the container ran out of memory (limit 64 MiB)",
  "failure_category": "oom",
  "retryable": false,
  "recovery": "The task exceeded its memory limit; raise required_resources.memory_mib.",
  "output_bytes": 1234,
  "container": {
    "runtime": "docker",
    "container_id": "3f9a...64 hex characters",
    "image": "python:3.12-alpine",
    "image_id": "sha256:...",
    "oom_killed": true,
    "started_at": "2026-11-28T10:00:01Z",
    "finished_at": "2026-11-28T10:00:03Z",
    "pull_seconds": 1.2,
    "start_seconds": 0.4,
    "peak_memory_mib": 63.5,
    "limits": {"cpu_cores": 1.0, "memory_mib": 64, "pids": 256, "disk_mib": 256, "network": "none", "read_only": true, "user": "65534:65534", "gpu": false},
    "lifecycle": [{"state": "created", "at": "..."}, {"state": "running", "at": "..."}, {"state": "completed", "at": "..."}]
  }
}
```

| Field | Rules |
|-------|-------|
| `termination_reason` | `exited`, `oom_killed`, `timeout`, `image_pull_failed`, `start_failed` (`lost` is coordinator-only); `exited` needs `exit_code` |
| `failure_category` | `image_pull`, `container_startup`, `execution`, `timeout`, `oom`, `node`, `communication` |
| `retryable`, `recovery` | the agent's retry advice and a recommendation of at most 512 characters; the coordinator stores them and does not act on them |
| `output_bytes` | bytes of output the agent captured (0 or more) |
| `container` | at most 16 `limits`, 32 `lifecycle` entries of at most 3 short keys; unknown keys are refused (`422`) |

The coordinator stores these in `execution_results` (revision `0003`) and links the result to the placement
decision that sent the task to that node (`placement_id`). `GET /tasks/{id}` returns them under `result`:

```json
"result": {
  "termination_reason": "oom_killed", "exit_code": 137, "success": false,
  "failure_category": "oom", "retryable": false, "recovery": "...", "output_bytes": 1234,
  "container": { "runtime": "docker", "...": "..." },
  "placement_id": "7c1d..."
}
```

## Agent health endpoint (loopback)

`GET http://127.0.0.1:8477/health` now includes an `execution` object (engine, Docker availability and
version, active containers with state, image usage) and the execution metrics under `metrics`
(see [Execution plane](../architecture/execution-plane.md#metrics)).
