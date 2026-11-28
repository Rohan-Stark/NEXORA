# Execution plane

Status: implemented (Phase 5). Decisions DM-0038 to DM-0044. Related: [Container runtime](container-runtime.md),
[Log streaming](log-streaming.md), [Security model](security-model.md), [Agent runtime](agent-runtime.md),
[Execution API](../api/execution.md). Code: `agent/execution/` (package `nexora_agent.execution`).

The execution plane runs entirely inside the agent. The coordinator never runs a workload: it stores task
state, receives logs and receives one result per attempt.

## Where it sits

```mermaid
flowchart TD
    C[Coordinator] -->|assignment on the heartbeat response| P[TaskPollingService]
    P --> R[RuntimeManager: registry, node state, reporting]
    R -->|ExecutionContext| M[ExecutionManager]
    M --> E[DockerExecutionEngine]
    E --> I[ImageManager]
    E --> B[ContainerBuilder]
    E --> L[ContainerLifecycleManager]
    E --> LC[LogCapture]
    E --> X[ExecutionMonitor]
    E --> K[CleanupManager]
    E --> S[ExecutionResultCollector]
    L --> D[(DockerClient)]
    I --> D
    LC --> D
    K --> D
    M --> W[Watchdog]
    LC -->|lines| LS[LogStreamer: durable batches]
    LS -->|POST /tasks/id/logs| C
    S -->|ExecutionResult| R
    R -->|outbox, persisted| O[TaskReporter]
    O -->|POST /tasks/id/result| C
```

The brief's `agent/app/execution/` tree maps onto the existing package layout like this:

| Requested module | Where it is |
|------------------|-------------|
| `execution_manager.py` | `execution/execution_manager.py` |
| `execution_context.py` | `execution/context.py` (extended: image, node, limits, retry policy, events, start time) |
| `execution_result.py` | `execution/result.py` (extended: failure, container metadata, output bytes) |
| `execution_event.py` | `execution/execution_event.py` |
| `runtime_state.py` | `execution/runtime_state.py` |
| `docker/docker_client.py`, `docker_executor.py`, `container_builder.py`, `image_manager.py`, `container_lifecycle.py`, `cleanup_manager.py` | `execution/docker/` with the same names |
| `logging/log_capture.py` | `execution/log_capture.py` |
| `logging/log_streamer.py`, `log_buffer.py`, `log_publisher.py` | already exist as `nexora_agent.logging.LogStreamer` (durable per-task queues, retry, persistence); not duplicated |
| `monitoring/execution_monitor.py`, `container_metrics.py`, `watchdog.py` | `execution/monitoring/` |

Additional modules: `failures.py` (categories), `output.py` (tail buffer, line assembler),
`result_collector.py` (`ExecutionResultCollector`).

## Workflow

```mermaid
sequenceDiagram
    participant RM as RuntimeManager
    participant EX as DockerExecutionEngine
    participant IM as ImageManager
    participant DK as Docker daemon
    participant CO as Coordinator
    RM->>EX: start(context)
    EX->>IM: validate + ensure(image)
    IM->>DK: inspect, pull if missing (retry)
    EX->>DK: create (limits, security policy) and start
    EX-->>RM: running execution (container id)
    RM->>CO: POST started (outbox)
    loop while the container runs
        DK-->>EX: stdout/stderr frames
        EX-->>RM: lines to the log streamer
        RM->>CO: POST logs (batches, retried)
    end
    DK-->>EX: exit (or timeout, or stop order)
    EX->>DK: inspect (exit code, OOM flag)
    EX->>EX: drain logs, cleanup, build result
    EX-->>RM: ExecutionResult
    RM->>CO: POST result (outbox, persisted before the first attempt)
```

1. **Validate**: the image reference and the allow-list; command, environment and limits.
2. **Resolve image**: present locally, or pulled with retries; state `pulling_image` only when a pull happens.
3. **Launch**: create the container under the node policy, start it, state `running`, run timeout clock starts.
4. **Stream logs**: both streams are followed from the first byte; lines go to the durable log streamer.
5. **Wait**: the supervisor waits in short slices so it can enforce the timeout and honour stop orders.
6. **Collect**: exit code, OOM flag and finish time come from `inspect`; output tails from the capture.
7. **Cleanup**: container, volumes, networks and temporary directory are removed; the result is archived
   locally; state `completed`.
8. **Report**: the result enters the outbox and is delivered until the coordinator acknowledges it.

Results are built after cleanup so the recorded lifecycle includes `cleaning` and `completed`.

## Execution context

One `ExecutionContext` per attempt, never shared: task id, attempt, node id, command, environment, image,
`ResourceLimits` (CPU cores, memory MiB, GPU), run timeout, working directory, `RetryPolicy` for pulls and
starts, an event log and `start_time`. The task's own environment is the only environment the container gets;
host variables never pass through.

## States

```mermaid
stateDiagram-v2
    [*] --> created
    created --> pulling_image: image missing
    created --> starting: image cached
    pulling_image --> starting
    starting --> running
    running --> exited: process ended on its own
    running --> stopped: timeout, stop order, watchdog
    running --> failed: daemon or node failure
    created --> failed
    pulling_image --> failed
    starting --> failed
    exited --> cleaning
    stopped --> cleaning
    failed --> cleaning
    cleaning --> completed
```

`completed` means cleanup finished; it says nothing about whether the task succeeded (that is the exit code
and the termination reason). Illegal transitions raise `StateTransitionError`; the table lives in
`runtime_state.py` and is tested for every legal and a set of illegal moves.

## Events

Every state change, image step, container action, limit warning, watchdog action and cleanup result is an
`ExecutionEvent` (bounded to 64 per execution). The runtime forwards them to the task's log stream as `system`
entries (for example `[container] container running (3f9a1c2b7d4e)`), so an operator reads the platform's account
next to the task's own output, and the timeline is stored with the result.

## Failure handling

See [Container runtime](container-runtime.md#failure-categories). Each failure has a category, a structured
error, a recovery recommendation and a retry decision; the category maps onto the coordinator's termination
reasons. The coordinator remains the only owner of task retries (`max_attempts`, opt-in failover).

## Supervision

* **Timeout**: the supervisor stops the container (SIGTERM, then SIGKILL after the grace period) at the deadline.
* **Watchdog** (background loop): kills a container still running `watchdog_grace_seconds` after its deadline,
  reports memory pinned at its limit, and removes containers this agent owns that no execution tracks.
* **Agent shutdown**: running containers get the shutdown grace; the rest are stopped and cleaned, not abandoned.
* **Agent restart**: `recover()` removes containers labelled with this agent's owner id before any task starts.

## Configuration

| Variable (`NEXORA_AGENT_`) | Default | Meaning |
|----------------------------|---------|---------|
| `EXECUTION_ENGINE` | `docker` | `docker`, or `local` (child processes; development and tests only) |
| `CONTAINER_NETWORK` | `none` | `none` or `bridge`; host and shared namespaces are impossible |
| `CONTAINER_USER` | `65534:65534` | container user; root is refused; empty means the image's own user |
| `CONTAINER_READ_ONLY` | `true` | read-only root file system |
| `CONTAINER_PIDS_LIMIT` | `256` | processes per container |
| `CONTAINER_DISK_LIMIT_MIB` | `256` | size of each writable tmpfs (`/tmp`, `/workspace`) |
| `CONTAINER_MAX_CPU_CORES`, `CONTAINER_MAX_MEMORY_MIB` | none | node-wide ceilings on a task's request |
| `ALLOWED_IMAGES` | `python,node,ubuntu` | repository patterns; `*` allows everything |
| `IMAGE_PULL_POLICY`, `IMAGE_PULL_TIMEOUT` | `if_not_present`, `300` | `always`, `never`; seconds |
| `MONITOR_INTERVAL`, `WATCHDOG_INTERVAL`, `WATCHDOG_GRACE_SECONDS` | `5`, `5`, `15` | supervision cadence |
| `LOG_DRAIN_TIMEOUT` | `10` | seconds to wait for output to end after the container exits |
| `EXECUTION_ARCHIVE_KEEP` | `50` | local result archives kept in `<state>/executions` |

`DOCKER_HOST` and the other standard Docker environment variables are honoured by the SDK.

## Metrics

Exposed in the `metrics` object of the loopback health endpoint (`GET /health`), counters and timings:

| Name | Meaning |
|------|---------|
| `task_execution_total`, `task_execution_success`, `task_execution_failure` | finished executions |
| `container_start_time`, `container_pull_time`, `execution_duration` | count, average, max, last and sum in seconds |
| `execution_timeout_count` | tasks stopped at their timeout |
| `log_delivery_failures` | log batches the coordinator did not accept (retried) |
| `result_delivery_failures` | result deliveries that failed (retried) |
| `cleanup_success_count`, `cleanup_failure_count` | executions fully cleaned up or not |
| `orphan_containers_removed` | leftovers removed at start-up or by the watchdog |
| `image_pull_count` | pulls performed |

The health endpoint also lists active containers with their state and the image usage table.

## Limits of this phase

* The Docker daemon tests (`tests/e2e/test_docker_e2e.py`) need a machine with Docker; the daemon-free suite
  uses an in-memory runtime behind the same `DockerClient` interface, with real subprocesses.
* Disk limits are tmpfs sizes (memory-backed); there is no per-container block quota.
* No image garbage collection; image usage is tracked, not pruned.
* One GPU per task through the NVIDIA runtime's device request; unverified without hardware.
