# Security model

What the execution plane does to keep a task from harming the node, the cluster or other tasks, and what it
does not. Decision: DM-0040. Code: `agent/execution/docker/container_builder.py`, `agent/config/settings.py`.

## Threat model

The agent runs code chosen by whoever can submit tasks (an operator today). The code is assumed to be buggy
or hostile: it may try to read the host, reach the network, exhaust CPU, memory, disk or processes, outlive
its timeout, or leave things behind. The agent and the coordinator are trusted; the Docker daemon is trusted
and effectively root on the node.

## Controls

| Risk | Control | Setting |
|------|---------|---------|
| Container escape through privileges | never `--privileged`; all Linux capabilities dropped; `no-new-privileges`; no extra devices (except one GPU when requested) | fixed |
| Running as root | numeric non-root user by default; root is refused in configuration | `CONTAINER_USER` |
| Writing to the image or host | read-only root file system; writable space only in size-limited tmpfs mounts (`/tmp` without exec, `/workspace`); no host mounts, no Docker socket | `CONTAINER_READ_ONLY`, `CONTAINER_DISK_LIMIT_MIB` |
| Network abuse and lateral movement | no network by default; host and container-shared network modes cannot be configured | `CONTAINER_NETWORK` |
| CPU hogging | CPU quota from the task's `cpu_cores`, capped at the host and the node ceiling | task, `CONTAINER_MAX_CPU_CORES` |
| Memory exhaustion | memory limit with swap disabled; the kernel kills the container and the agent reports `oom_killed` | task, `CONTAINER_MAX_MEMORY_MIB` |
| Fork bombs | process limit | `CONTAINER_PIDS_LIMIT` |
| Infinite loops | run timeout from the task; SIGTERM then SIGKILL; the watchdog kills what is still running past the deadline plus a grace period | `timeout_seconds`, `WATCHDOG_GRACE_SECONDS` |
| Disk filling through logs | json-file log driver capped per container; the agent caps captured output | fixed |
| Unwanted software | image allow-list; invalid references refused | `ALLOWED_IMAGES` |
| Leaking node secrets | the container receives only the task's own environment, never the agent's; names starting `NEXORA_` are reserved and set by the agent | fixed |
| Leftover state | container, volumes, networks and temporary files removed after every execution; orphan sweep at start-up | fixed |

## Tradeoffs

* **No network by default** breaks tasks that download dependencies or call services. The alternative modes are
  `bridge` only; a per-task opt-in is a future task field (not in the API yet). Operators who need the network
  set `CONTAINER_NETWORK=bridge` for the whole node, which trades isolation for usefulness.
* **Read-only root plus tmpfs** means tasks cannot install packages into the image or keep large scratch data;
  the 256 MiB default tmpfs is counted against the container's memory because tmpfs lives in RAM.
* **Non-root by default** can break images that need root; set `CONTAINER_USER` to a specific uid or empty to use
  the image's user (an explicit, visible weakening).
* **The Docker daemon is root**: anyone who controls the agent's Docker access controls the node. The agent
  never exposes the Docker socket to tasks and never takes image or command text into a shell on the host.
* **Allow-list by repository, not by digest**: a tag can move. Pin digests in task images where it matters
  (`name@sha256:...` is accepted).
* **Shared kernel**: containers are not virtual machines. Kernel exploits are out of scope; use a sandboxed
  runtime (gVisor, Kata) at the Docker level if tasks are untrusted. The agent works with any Docker runtime.

## What is not covered

Authentication of operators, per-tenant isolation, secrets management for tasks, seccomp/AppArmor profile
tuning beyond Docker's default profile, image scanning and signature verification. None is in this phase.

## Verification

* Unit tests assert every flag the builder produces and every flag the SDK client sends (read-only, cap drop,
  user, memory and swap limits, pids, network, `privileged=False`, init, tmpfs options).
* The Docker end-to-end test runs a probe inside a real container and checks uid 65534, a read-only root file
  system, a writable `/workspace` and a blocked network. It needs a Docker host and has not run on the
  development machine used for this phase.
