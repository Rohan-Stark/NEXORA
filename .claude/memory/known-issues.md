# Known issues

| ID | Issue | Impact | Resolution path |
|----|-------|--------|-----------------|
| KI-01 | Docker is not installed on the authoring machine, so `docker compose up` and `docker compose config` were not executed locally. The Compose file was checked for YAML validity only. | Compose behavior unverified locally | Run `docker compose config` and `docker compose up -d` after installing Docker; CI also runs `docker compose config` |
| KI-02 | Resolved for the workspace: the selected environment is Python 3.12.16. | None | Use the project virtual environment |
| KI-03 | Reference repositories (Kubernetes, Nomad, Ray, Temporal, Airflow, Coolify, OpenTelemetry Collector) were not cloned. `reference-study.md` is based on their public architecture documentation, not code reading. | Pattern notes unverified against source | Run `infra/scripts/clone-references.ps1` (or `.sh`) and review at the G1 design review or the start of Phase 2 |
| KI-04 | No Git remote, so CI has not run. | CI workflow unexercised | Push to a remote and confirm the workflow is green |
| KI-05 | Resolved locally: coordinator, agent and scheduler integration and e2e suites ran against local PostgreSQL and Redis (1403 passed, 92.23 % coverage). The hosted CI job has still not run (KI-04). | None locally | Confirm in CI |
| KI-06 | Agent integration and e2e tests now run on Windows against the real coordinator. Linux and macOS were not exercised. | Non-Windows behaviour unverified | Run the hosted `agent` job on Linux and macOS |
| KI-07 | Local process execution runs tasks with the agent's privileges and does not enforce CPU or memory requests. | A task can exhaust the machine | Docker execution engine (later phase); operators run agents under a restricted account |

| KI-08 | Tags, priority and estimated runtime are accepted but not enforced by the scheduler (nodes report no tags; no priority column). | Callers may assume they take effect | DM-0037; add node labels and a priority column |
| KI-09 | The container-runtime placement filter is off by default because execution is local-process. | A node without Docker can receive tasks | DM-0034; enable with Prompt 5 |
| KI-10 | Scheduler metrics are per-process counters and reset on restart. | No history across restarts | Metrics backend decision (R-06) |
