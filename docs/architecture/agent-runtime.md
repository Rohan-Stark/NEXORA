# Agent runtime

The agent is the worker plane. It runs on every participating machine, measures it, registers it, sends
heartbeats, runs the tasks it is given, streams their output and reports results. It never decides where
work runs and never keeps authoritative cluster state (DM-0010, DM-0013, DM-0016).

Decisions: DM-0025 to DM-0032. Wire contracts: [API contracts](api-contracts.md). The generated runtime
state documentation is [Agent state machine](agent-state-machine.md).

## Architecture

```mermaid
flowchart LR
    subgraph Agent process
        main[main / application] --> rt[RuntimeManager]
        hb[HeartbeatService] -->|response| poll[TaskPollingService]
        poll -->|TaskSpec| rt
        rt --> eng[ExecutionEngine]
        eng -->|lines| ls[LogStreamer]
        rt --> rep[TaskReporter outbox]
        reg[NodeRegistrationService] --> col[Collectors]
        hb --> smp[UsageSampler]
        rt --> st[(state.json)]
        rep --> st
        ls --> st
        health[Health endpoint 127.0.0.1] --> rt
    end
    api[ApiClient / httpx] --> coord[(Coordinator)]
    reg --> api
    hb --> api
    rep --> api
    ls --> api
```

All connections are outbound (DM-0010). The only listening socket is the loopback health endpoint.

| Package | Responsibility |
|---------|----------------|
| `app/` | Wiring (`container.py`), startup and shutdown (`application.py`), retry policy, metrics, identity, health server, operating-system specifics (`osdep.py`) |
| `config/` | `AgentSettings` (Pydantic Settings) and validation |
| `collectors/` | Hardware discovery and the unified `NodeHardwareSnapshot` |
| `communication/` | `ApiClient` (single-attempt HTTP) and the wire models |
| `heartbeat/` | `UsageSampler` and `HeartbeatService` |
| `services/` | `NodeRegistrationService`, `TaskPollingService`, `TaskReporter` |
| `runtime/` | `RuntimeManager`, task registry and the runtime task DTO |
| `execution/` | `ExecutionEngine`, `ExecutionManager` and the Docker execution plane (see [Execution plane](execution-plane.md)), `LocalExecutionEngine` (development), context and result types |
| `logging/` | Structured JSON logger and the `LogStreamer` |
| `state/` | `NodeStateMachine` and the JSON `LocalStore` |
| `exceptions/` | Structured error types |

Dependencies are injected through constructors; `build_container(settings)` is the only place that knows
the concrete classes. The runtime is a single asyncio event loop; blocking probes run in worker threads.

## Runtime lifecycle

```mermaid
sequenceDiagram
    participant A as Application
    participant R as Registration
    participant C as Coordinator
    participant H as Heartbeat
    participant T as Runtime
    A->>A: load settings, configure logging, take instance lock, load state.json
    A->>R: discover hardware
    R->>C: POST /nodes/register (join token), retried until it answers
    C-->>R: node id, node token, agent config
    R->>A: persist node, state ONLINE
    A->>H: start heartbeats
    A->>T: start runtime (restore outbox, reap orphans), state IDLE
    loop every interval
        H->>C: POST /nodes/heartbeat (usage, active tasks)
        C-->>H: assignments, stop orders
        H->>T: dispatch (validated TaskSpec)
        T->>C: POST /tasks/{id}/started, /logs, /result
    end
    A->>T: stop polling, drain tasks, flush logs and reports
    A->>A: persist state OFFLINE, release the lock
```

Startup: load settings, initialise the logger, load the previous state, discover hardware, register
(retrying with backoff while the coordinator is unavailable; a rejected join token stops the agent with
exit code 1), start heartbeats, start task polling, start the runtime, then wait for a stop signal or a
fatal runtime error. Exit codes: 0 normal, 1 failure, 2 invalid configuration, 3 another agent already uses
the state directory.

Steady state: each heartbeat reports measured CPU, memory, GPU and disk usage, Docker availability and the
tasks the agent is responsible for (including a finished task whose result is not yet acknowledged, so the
coordinator does not declare it lost). The response may carry assignments, which the runtime runs, and stop
orders, which kill the process and report nothing (the coordinator has already decided).

Pause and resume: `pause()` stops starting new tasks while heartbeats and running tasks continue;
unaccepted assignments are redelivered until the runtime resumes.

Shutdown (SIGINT, SIGTERM, Ctrl+Break): stop accepting work, wait up to `SHUTDOWN_GRACE_SECONDS` for
running tasks, kill the rest without reporting them (the coordinator's loss rules apply, DM-0016), flush
logs, deliver or persist reports, persist the state, close the client.

Restart recovery: undelivered `started` and `result` reports and log batches are restored and delivered
after registration; processes recorded by the previous instance are terminated (matched by pid and creation
time).

## Collector design

Each collector is a function returning a frozen Pydantic DTO and a `CollectionStatus`
(`ok`, `not_present`, `unsupported`, `permission_denied`, `unavailable`). Expected conditions never raise.

| Collector | Measures | Notes |
|-----------|----------|-------|
| `system.py` | Hostname, operating system, version, architecture, machine UUID | Unsupported OS or architecture stops the agent. The machine id is `uuid5` of the OS identifier (never sent raw), or a generated UUID kept in the state directory |
| `cpu.py` | Logical and physical count, model, frequency | Model from the registry, `/proc/cpuinfo` or `sysctl` |
| `memory.py` | Total and available MiB | |
| `gpu.py` | Presence, model, count, memory | Present only when `nvidia-smi` lists a device (DM-0019). Other adapters are `unsupported`. A missing tool is `not_present`; a permission error is `permission_denied` |
| `disk.py` | Capacity and free space of the work directory's filesystem, fixed partitions | Unreadable mounts are skipped and listed |
| `network.py` | Interfaces, addresses, primary address | The primary address is the one the OS would use to reach the coordinator |
| `docker.py` | Docker reachability and version | A reported condition, never a failure |

`NodeHardwareSnapshot` combines them and lists warnings for degraded probes. Operating system specifics
are confined to `app/osdep.py`. Probe seams (`runner`, `usage_reader`, `client_factory`) are injectable so
that failure paths are tested with real code and injected failures.

## Execution design

`ExecutionEngine` starts a command (`start(context) -> RunningExecution`) and the running execution can
be awaited (`wait() -> ExecutionResult`) or stopped. The default engine is `ExecutionManager`, which runs
each task in its own Docker container ([Execution plane](execution-plane.md),
[Container runtime](container-runtime.md)). `LocalExecutionEngine` runs child processes and is selected
only with `NEXORA_AGENT_EXECUTION_ENGINE=local` (development and the daemon-free test suites); it
enforces no limits and ignores the image. The command classification below describes the local engine.

Command classification (DM-0030):

| Task `command` | Kind | Run as |
|----------------|------|--------|
| one string | shell | `/bin/sh -c` or `cmd.exe /c` |
| `python`, `python3`, `py` first | python | the agent's interpreter and the remaining arguments |
| first item ends in `.py`, `.sh`, `.ps1`, `.bat`, `.cmd` | script | the interpreter for that extension, where the platform has one |
| anything else | program | the argument vector, no shell |

`ExecutionResult` is structured: termination reason (`exited`, `oom_killed`, `timeout`, `image_pull_failed`,
`start_failed`), exit code,
duration, error message, captured stdout and stderr tails with truncation flags, start and finish times.
It maps one-to-one onto the coordinator's result request; Windows' unsigned exit codes are converted to
signed 32-bit values. Children get a scrubbed environment (no secret-looking host variables, no
`NEXORA_*`), the task's own variables and `NEXORA_TASK_ID` and `NEXORA_ATTEMPT`, a fresh working
directory and unbuffered UTF-8 Python output.

Limits (local engine): resource requests are not enforced and the image is ignored. The Docker engine enforces
them.

## Error handling model

Every deliberate error is an `AgentError` with a stable `code`, a `retryable` flag and a context map
(`to_dict()`): `ConfigurationError`, `UnsupportedPlatform`, `LocalStoreError`, `AgentAlreadyRunning`,
`StateTransitionError`, `CoordinatorUnavailable` (retryable), `ApiError` and `AuthenticationRejected`,
`RegistrationFailure`, `HeartbeatFailure`, `TaskValidationFailure` and `ExecutionFailure`.

| Coordinator answer | Raised as | Action |
|--------------------|-----------|--------|
| connection error, timeout, 408, 425, 429, 5xx | `CoordinatorUnavailable` | retry with backoff; node OFFLINE after repeated heartbeat failures |
| 401 | `AuthenticationRejected` | re-register (new node token); keep queued data |
| other 4xx (403, 404, 409, 413, 422) | `ApiError` | drop the item and count it; a 413 log batch is split first |
| 2xx that does not match the contract | `ApiError` (`invalid_response`) | not retried |

A start failure of a task is not an agent error: it is reported as `start_failed`. Unexpected exceptions in
a task runner are logged and reported as `start_failed` with an `agent error` message so no task is left
running forever.

## Retry strategy

`RetryPolicy(max_attempts, base_delay, max_delay, multiplier=2, jitter)`: the wait before retry `n` is
`min(max_delay, base_delay * 2^(n-1))`, shortened by a random fraction of up to `jitter`.
`max_attempts=None` retries until success.

| Operation | Policy | After exhaustion or refusal |
|-----------|--------|-----------------------------|
| Registration | unbounded | OFFLINE and retry; a rejected token is fatal (ERROR) |
| Heartbeat and task fetch | up to 3 attempts inside one interval, delays capped at half the interval | counted failure; the next heartbeat is the retry |
| `started` and `result` | FIFO outbox: inline attempts, then backoff between rounds, persisted after the first failure | dropped only when refused by the coordinator or when the outbox cap is exceeded |
| Logs | per-task ordered queue, unbounded attempts, backoff capped at `RETRY_MAX_DELAY`, persisted | dropped when refused, or oldest-first beyond `LOG_MAX_PENDING_ENTRIES` |

Every retry increments `retry_count` and is logged with its delay.

## Configuration

The six names required by the brief are accepted with or without the `NEXORA_AGENT_` prefix; all other
settings use the prefix.

| Variable | Default | Meaning |
|----------|---------|---------|
| `COORDINATOR_URL` | required | `http(s)://host:port`, no credentials |
| `JOIN_TOKEN` | required | registration token (secret) |
| `NODE_NAME` | host name | name registered as the node's hostname |
| `HEARTBEAT_INTERVAL` | `5` | seconds, 0.1 to 30 |
| `LOG_LEVEL` | `INFO` | `DEBUG` to `CRITICAL` |
| `NODE_TAGS` | none | comma-separated or JSON list; local only (the contract has no tag field) |
| `ENVIRONMENT` | `development` | `development`, `staging`, `production`, `test` |
| `STATE_DIR` | per platform | `%LOCALAPPDATA%\Nexora\agent`, `~/.local/state/nexora-agent`, `~/Library/Application Support/Nexora/agent` |
| `RETRY_MAX_ATTEMPTS`, `RETRY_BASE_DELAY`, `RETRY_MAX_DELAY`, `RETRY_JITTER` | `5`, `0.5`, `30`, `0.2` | retry policy |
| `OFFLINE_AFTER_FAILED_HEARTBEATS` | `3` | failed cycles before OFFLINE |
| `HTTP_CONNECT_TIMEOUT`, `HTTP_TIMEOUT` | `5`, `15` | seconds |
| `LOG_FLUSH_INTERVAL`, `LOG_MAX_PENDING_ENTRIES`, `LOG_FINAL_FLUSH_TIMEOUT` | `1`, `50000`, `10` | log streaming |
| `OUTBOX_MAX_ENTRIES` | `1000` | undelivered reports kept |
| `SHUTDOWN_GRACE_SECONDS`, `KILL_GRACE_SECONDS` | `10`, `5` | shutdown and process termination |
| `TASK_OUTPUT_CAPTURE_BYTES` | `65536` | captured tail per stream |
| `HEALTH_ENABLED`, `HEALTH_HOST`, `HEALTH_PORT` | `true`, `127.0.0.1`, `8477` | health endpoint (loopback only) |
| `EXECUTION_ENGINE` and the `CONTAINER_*`, `IMAGE_*`, `ALLOWED_IMAGES`, `MONITOR_*`, `WATCHDOG_*` settings | `docker`, restrictive | see [Execution plane](execution-plane.md#configuration) |

Run: `NEXORA_AGENT_COORDINATOR_URL=... NEXORA_AGENT_JOIN_TOKEN=... python -m nexora_agent`
(`--env-file` reads a dotenv file, `--version`, `--print-state-docs`).

## Observability

Logs are one JSON object per line with `node_id`, `node_name`, `task_id`, `request_id` and `service_name`
on every record; secrets are redacted. The outgoing `X-Correlation-Id` is the log `request_id`.

`GET http://127.0.0.1:8477/health` returns the state, node identity, tasks, pending reports and log
entries, heartbeat status, recent state transitions and the counters (HTTP 200 while ONLINE, IDLE or BUSY,
503 otherwise). `GET /metrics` returns the counters: `heartbeat_success_count`, `heartbeat_failure_count`,
`task_execution_count`, `task_failure_count`, `registration_count`, `retry_count`, plus
`logs_sent_count`, `logs_dropped_count` and `deliveries_dropped_count`.
