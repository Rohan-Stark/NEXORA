# Container runtime

How the agent talks to Docker and runs one task in one container. Code: `agent/execution/docker/`.
Decisions DM-0038, DM-0041, DM-0043, DM-0044.

## The abstraction

`DockerClient` (abstract) is the only way anything in the agent reaches a container runtime:

| Operation | Method |
|-----------|--------|
| reachability, version, CPUs, memory | `ping` |
| image present / pull | `inspect_image`, `pull_image` |
| create, start, stop (SIGTERM then SIGKILL after a grace period), kill, remove | `create_container`, `start_container`, `stop_container`, `kill_container`, `remove_container` |
| inspect (state, exit code, OOM flag, labels) | `inspect_container` |
| wait for exit in short slices | `wait_container` |
| follow one output stream; read stored logs | `stream_logs`, `get_logs` |
| resource sample | `stats` |
| orphan discovery | `list_containers`, `list_volumes`, `list_networks`, `remove_volume`, `remove_network` |

`SdkDockerClient` implements it on the Docker SDK. It is the only module that imports `docker` (the hardware
probe's reachability check goes through `default_sdk_client` in the same module). Blocking SDK calls run on a
dedicated thread pool; SDK and HTTP errors are translated into `DockerError` subclasses with a retry hint
(`DockerUnavailable` and `DockerTimeout` are retryable, a missing image or a denied pull is not).

Tests use `FakeDockerClient` (`tests/docker_fake.py`), a second implementation whose containers are local
subprocesses; the SDK client is tested against a mocked SDK for the exact arguments it sends.

## Image management

`ImageManager.ensure(reference)`:

1. validates the reference (syntax, length) and the **allow-list**: each entry is a pattern matched against the
   repository name (`python`, `node`, `ubuntu` by default; `ghcr.io/acme/*`; `*`);
2. returns the local image when present (policy `if_not_present`), or pulls when missing (always when the policy
   is `always`; refuses when it is `never`);
3. retries transient pull failures with backoff; a missing manifest or denied access is permanent;
4. serialises concurrent pulls of the same image, and records use counts, pull counts and the image id.

`update(reference)` pulls again explicitly. Pull time is a metric (`container_pull_time`). A task naming an
image outside the allow-list fails before anything is pulled (`image_not_allowed`, not retried).

## Building the container

`ContainerBuilder` is the one place that decides isolation and limits:

| Aspect | Setting |
|--------|---------|
| Command | exec form as given; a single string with spaces runs through `/bin/sh -c`; none means the image default |
| Environment | the task's variables plus `NEXORA_TASK_ID`, `NEXORA_ATTEMPT` (not overridable) and `PYTHONUNBUFFERED=1` |
| CPU | `nano_cpus` from `cpu_cores`, capped at the host's CPUs and the node ceiling |
| Memory | `mem_limit` and an equal `memswap_limit` (no swap), capped at the node ceiling; at least 16 MiB |
| Processes | `pids_limit` (default 256), stops fork bombs |
| Disk | `/tmp` (no exec) and `/workspace` as size-limited tmpfs; root file system read-only |
| Network | `none` by default |
| User | `65534:65534`; root refused |
| Capabilities | all dropped; `no-new-privileges`; never privileged; `init` process for signal handling and zombie reaping |
| GPU | a device request for one GPU, only when the task asks for it |
| Labels | `nexora.managed`, `nexora.owner` (per agent state directory), `nexora.task_id`, `nexora.attempt` |
| Log driver | json-file with a size cap, so a runaway task cannot fill the host disk |

The limits actually applied are returned in the stored result (`container.limits`).

## Lifecycle manager

`ContainerLifecycleManager` registers each execution (`ExecutionRecord`: context, events, state machine,
container id, timings, stop reason, last stats) and performs create, start, stop, kill and remove. `start`
moves `starting` to `running` and records the start time as a metric. `stop` is graceful and falls back to a kill
if the daemon refuses. The record is the shared view the watchdog and monitor use.

## Failure categories

| Category | Typical cause | Termination reason sent | Retry decision |
|----------|---------------|-------------------------|----------------|
| `image_pull` | missing tag, denied, registry or network down | `image_pull_failed` | `retry` for transient, `do_not_retry` for permanent |
| `container_startup` | command not found, bad limits, disallowed image, runtime refused | `start_failed` | `do_not_retry` for a command or configuration problem, `retry_elsewhere` otherwise |
| `execution` | the command ran and exited non-zero | `exited` with the exit code | `do_not_retry` |
| `timeout` | exceeded `timeout_seconds` | `timeout` | `do_not_retry` |
| `oom` | exceeded the memory limit | `oom_killed` | `do_not_retry` |
| `node` | Docker daemon unreachable, container vanished, supervision crashed | `start_failed` | `retry_elsewhere` |
| `communication` | coordinator unreachable | none (a delivery problem, not a task outcome) | `retry` (the outbox does it) |

Every failed result carries `failure_category`, `retryable`, a `recovery` sentence and the error message.
The coordinator keeps owning retries: it retries only tasks submitted with `max_attempts > 1` (and, opt-in,
start failures through failover); the agent's decision is advice stored with the result.

## Cleanup

`CleanupManager.cleanup(record)` after every execution, successful or not:

1. remove the container with its anonymous volumes (up to three attempts with backoff), then confirm it is gone;
2. remove volumes and networks labelled with the task id and the agent's owner id;
3. remove the temporary working directory;
4. count `cleanup_success_count` or `cleanup_failure_count` and emit a `cleanup` event.

`sweep()` removes every labelled container (and volume, network) the agent owns that no execution tracks,
skipping anything younger than a minimum age so an execution that has just created its container is not
swept. It runs at start-up with no age limit and from the watchdog periodically. After a failed cleanup the
container stays tracked as an orphan until the next sweep removes it, which is how "no orphan containers"
holds even when the daemon was briefly down.

## Result collection

`ExecutionResultCollector` builds the result after cleanup: exit code, start and finish time, duration,
success flag, failure info, output bytes, output tails with truncation flags, and `ContainerMetadata` (runtime,
container and image id, OOM flag, pull and start seconds, peak memory, limits, lifecycle timeline). It also
writes a local archive (`<state>/executions/<task>-<attempt>.json`, the newest 50) with the result and the
events, so the node keeps its own record if the coordinator never hears it.

## Monitoring

`ExecutionMonitor` samples CPU, memory, processes and network of each running container every
`monitor_interval` seconds, keeps the peak memory (stored in the result) and warns once when memory or
processes reach 90 % of their limit. `Watchdog` is described in [Execution plane](execution-plane.md#supervision).

## Performance targets

| Target | How it is checked |
|--------|-------------------|
| Container start under 5 s (image cached) | `container_start_time` metric; asserted in the Docker e2e test |
| Image pull measured | `container_pull_time` metric, recorded in the result as `pull_seconds` |
| Log delay under 2 s | log batches flush every `LOG_FLUSH_INTERVAL` (default 1 s) |
| Result delivery under 5 s | delivered as soon as the coordinator answers; retried with backoff otherwise |
| Cleanup success 100 %, orphans 0 | `cleanup_*` and `orphan_containers_removed` metrics; the Docker e2e tests assert no labelled container remains |

Measured numbers need a Docker host; see the status notes in [Execution plane](execution-plane.md#limits-of-this-phase).
