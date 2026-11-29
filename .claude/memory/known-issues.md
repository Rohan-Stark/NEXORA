# Known issues

| ID | Issue | Impact | Resolution path |
|----|-------|--------|-----------------|
| KI-01 | Docker is not installed on the authoring machine, so `docker compose up` and `docker compose config` were not executed locally. The Compose file was checked for YAML validity only. | Compose behavior unverified locally | Run `docker compose config` and `docker compose up -d` after installing Docker; CI also runs `docker compose config` |
| KI-02 | Resolved for the workspace: the selected environment is Python 3.12.16. | None | Use the project virtual environment |
| KI-03 | Reference repositories (Kubernetes, Nomad, Ray, Temporal, Airflow, Coolify, OpenTelemetry Collector) were not cloned. `reference-study.md` is based on their public architecture documentation, not code reading. | Pattern notes unverified against source | Run `infra/scripts/clone-references.ps1` (or `.sh`) and review at the G1 design review or the start of Phase 2 |
| KI-04 | No Git remote, so CI has not run. | CI workflow unexercised | Push to a remote and confirm the workflow is green |
| KI-05 | Resolved locally: coordinator, agent and scheduler integration and e2e suites ran against local PostgreSQL and Redis (1403 passed, 92.23 % coverage). The hosted CI job has still not run (KI-04). | None locally | Confirm in CI |
| KI-06 | Agent integration and e2e tests now run on Windows against the real coordinator. Linux and macOS were not exercised. | Non-Windows behaviour unverified | Run the hosted `agent` job on Linux and macOS |
| KI-07 | The local engine (`EXECUTION_ENGINE=local`) runs tasks with the agent's privileges and enforces no limits. | A task can exhaust the machine | Resolved for the default: Docker enforces limits. Use `local` only for development |

| KI-08 | Tags, priority and estimated runtime are accepted but not enforced by the scheduler (nodes report no tags; no priority column). | Callers may assume they take effect | DM-0037; add node labels and a priority column |
| KI-09 | Resolved: the container-runtime filter is on by default (DM-0044). Nodes on the local engine must be paired with a coordinator that sets it to false. | None | - |
| KI-10 | Scheduler metrics are per-process counters and reset on restart. | No history across restarts | Metrics backend decision (R-06) |

| KI-11 | The real Docker path has never run: `SdkDockerClient` is verified against a mocked SDK, the engine against an in-memory runtime. The e2e tests for a real daemon skip here. | Behavioural differences in real Docker (stream framing, stop semantics, tmpfs ownership, OOM reporting) are unproven | Run `tests/e2e/test_docker_e2e.py` on a Docker host (pending-work) |
| KI-12 | Disk limits are tmpfs sizes (RAM-backed, counted in the memory limit); there is no block quota. | Large scratch data needs memory | Storage-driver quotas or volumes with limits, later |
| KI-13 | Log entries still in the agent's memory when the process is killed are lost (about one flush interval); beyond 50 000 pending entries the oldest are dropped. | Rare, bounded log loss | Disk-backed spill, later (DM-0042) |
| KI-14 | `node` and `container_startup` failures both report `start_failed` to the coordinator. | Coarse reason, category tells them apart | DM-0043 |
| KI-15 | The dashboard has no authentication: anyone who can reach it acts as the operator (DM-0047). | Must run on a trusted network | Operator login in a later phase |
| KI-16 | Scheduler status and decision counters are per coordinator process (DM-0046). | With several coordinators the page shows the instance that answered | Shared status through Redis |
| KI-17 | The dashboard polls (default 5 s); there is no push. | A change appears within one interval | Server-sent events later (DM-0048) |
| KI-18 | Page-readiness timings on the 4 GiB development PC vary from 150 ms to over 2 s under memory pressure; the budgets passed in most runs but one page missed once. | Perf budgets are noisy here | Measure on a normal workstation or CI; `E2E_PERF_FACTOR` relaxes them |
| KI-19 | Task priority is strict: no aging, no preemption (DM-0045). | A steady stream of high-priority tasks can starve low ones | Aging or quotas later |
| KI-20 | The dashboard was verified in Chromium only. | Firefox and Safari layout and behaviour unchecked | Add Playwright projects |
| KI-21 | Benchmarks were measured on a 4 GiB machine with 150-200 MiB free, the load generator sharing the coordinator's four cores, and no Docker (execution used the local engine; registration, heartbeat and scheduling used simulated nodes). | Every number is a pessimistic lower bound | Re-run on a dedicated host with Docker (docs/testing/benchmark-reports.md) |
| KI-22 | Placement throughput fell from 10-12 tasks/s to 4 tasks/s behind a 5 000-task backlog while per-decision time stayed near 10 ms; the cause was not profiled. | Bursts of thousands of tasks drain slowly | Profile first, then batch commits (docs/architecture-review.md) |
| KI-23 | Placement-to-start latency grew from 0.6 s to 10 s as 10 to 50 tasks were handed to two agents (local engine). Not profiled. | Large bursts to few nodes start slowly | Profile the agent start path; launch concurrently within a heartbeat |
| KI-24 | The agent state file has no explicit ACL on Windows (S-09); it holds identity and queued results, not the node token (DM-0028). | Other local users of the same profile permissions could read it | Set an owner-only ACL on Windows |
| KI-25 | `scripts/dev_cluster.py --simulated-nodes` registers fake nodes that only pretend to run tasks, with random machine ids each run, so offline duplicates accumulate in a reused database. | Rehearsal data can be mistaken for real; stale nodes | Use a fresh database; screenshots and the demo script disclose it |
| KI-26 | In the final Phase 7 runs one dashboard page-readiness median missed its 500 ms budget each time on the memory-starved PC, a different page each run (KI-18). | Perf budgets are noisy here | Measure on a normal workstation or CI |
