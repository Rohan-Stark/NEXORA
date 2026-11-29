# Final report

Project: **Nexora** (working name DevMesh). Version 0.6.0 plus the Phase 7 hardening (lockstep SemVer, unreleased).
This is the Prompt 7 completion report: what exists, what was verified and how, what was not verified, and what to do next.

## 1. Architecture summary

One FastAPI coordinator (modular monolith) holds the truth in PostgreSQL and a disposable live-state cache in Redis; an
agent on every node registers, heartbeats outbound only, receives work in heartbeat responses, runs it in a hardened
Docker container, streams logs and reports a structured result; a Next.js console reads everything through a server-side
token proxy. The scheduler is a leader-locked loop around a pure placement engine (hard filters, weighted scoring,
deterministic selection) that stores an explanation for every decision; failover returns work from unhealthy nodes using
attempt-numbered fencing. See [system design](architecture/system-design.md), the
[walkthrough](interview/architecture-walkthrough.md) and the [architecture review](architecture-review.md).

## 2. Final acceptance checklist

| Requirement | Status | Evidence |
|-------------|--------|----------|
| Repository organised | Met | Layout in the README; `coordinator/`, `agent/`, `dashboard/`, `tests/`, `benchmarks/`, `scripts/`, `docs/`, `.claude/` |
| Documentation complete | Met | README, architecture, deployment, runbooks (4), interview package (4), demo script, security and architecture reviews, observability checklist |
| Unit, integration and end-to-end tests pass | Met with one caveat | @@PY@@ (the real-Docker e2e tests skip: no daemon on this machine) |
| Coverage at least 85 % | @@COVSTATUS@@ | @@COV@@ |
| Dashboard tests pass | Met with one caveat | @@DASH@@ |
| Benchmark reports | Met | `benchmarks/reports/*.md`, summary in [benchmark reports](testing/benchmark-reports.md) |
| Fault-injection tests | Met | `tests/e2e/fault_injection/`: coordinator outage, Redis down, Docker unavailable, network blackhole and reset; node crash in `failover_flow` |
| Security review | Met | [security review](security-review.md): nine findings, one fixed in this phase, rest accepted or scheduled |
| Architecture review | Met | [architecture review](architecture-review.md) |
| Observability checklist | Met | [checklist](observability/checklist.md), with a note on what is asserted versus exercised |
| Demo script, interview package, open-source packaging | Met | [demo script](demo/demo-script.md), [interview package](interview/project-summary.md), LICENSE, CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, ROADMAP, issue and PR templates |
| Installable from scratch | Partly verified | `pip install -e` for both packages, Alembic from an empty database (every e2e run), `npm ci` and `next build`; **not** run on a clean machine or from a fresh clone |
| Full cluster runnable locally in 10 minutes | Verified on this machine | `scripts/dev_cluster.py --engine local --simulated-nodes 3` started migrations, coordinator, agent and dashboard in about 30 s and ran a GPU task to success with logs; a clone and a Docker-based start were not exercised |
| Demonstrate failover | Verified in tests | `tests/e2e/failover_flow` kills an agent mid-task and checks the task finishes elsewhere; the live demo step is optional |

## 3. What was verified, and how

| Layer | Method | Result |
|-------|--------|--------|
| Static | ruff (lint and format), strict mypy on both packages, `tsc`, `next lint`, mkdocs `--strict` | @@STATIC@@ |
| Python | unit, integration and e2e against real PostgreSQL and Redis | @@PY@@ |
| Whole-system e2e | Real uvicorn coordinator, real agent processes, scheduler and sweeper loops on the system clock | 8 scenario groups plus fault injection, all passing (see `tests/e2e/`) |
| Dashboard | Vitest and Testing Library, MSW-backed view tests, Playwright with axe against a real coordinator | @@DASH@@ |
| Benchmarks | Real coordinator subprocess, real PostgreSQL and Redis, HTTP load | See [benchmark reports](testing/benchmark-reports.md) |
| Rehearsal | `scripts/dev_cluster.py` with a real agent and three simulated nodes; GPU task placed, run, logged, completed | Worked; screenshots in `docs/images/` |

### Defects found and fixed during this phase

- Dashboard proxy accepted cross-site form posts with the operator token attached (S-01): fixed and tested (DM-0052).
- The security review wrongly said the agent stores its node token on disk; corrected (it does not, DM-0028).
- Several agents on one PC collapsed into one node (identity from the OS machine id): tests and the launcher use a
  per-agent generated identity.
- A blocking stop in an async test froze the in-process coordinator and caused a flaky agent test: fixed.
- Test defects: a wrong Redis attribute in the heartbeat test, an over-eager log assertion in the network-fault test.
- Benchmark metering read 0 % CPU because the Windows venv launcher is a parent process: metering is now per process tree.
- Lint: one real loop-variable binding hazard and a shadowed fixture; tooling directories got explicit rule exemptions.

## 4. What was not verified

- **Real Docker execution.** No Docker daemon exists on this machine. The Docker client is verified against a mocked SDK and
  the engine against an in-memory runtime; the real-daemon e2e tests (`tests/e2e/test_docker_e2e.py`) exist and skip. All
  whole-system runs used the local process engine. This is the largest gap (KI-11).
- **Real multi-machine, GPU and Tailscale operation.** Windows, Linux and macOS nodes were simulated or ran on one PC.
- **Browsers other than Chromium; a hosted CI run; a clean-clone install; soak and long-outage behaviour.**
- **Benchmarks on a dedicated host.** They ran on a 4 GiB machine at about 95 % memory use with the load generator sharing
  the cores, so every figure is a pessimistic lower bound. Two slowdowns (deep-backlog placement, start latency under
  concurrency) are measured but not yet explained.
- **Dashboard page-readiness budgets.** On this machine one page median missed its 500 ms budget in each full Playwright run,
  a different page each time (timings varied 150 ms to over 2 s); the budgets were not weakened.

## 5. Technical achievements

- A deterministic, fully explained scheduler: a pure engine costing 60-80 µs per node and a stored explanation for every
  placement and every refusal.
- A failure-safe protocol: attempt-numbered fencing, idempotent submission, ordered durable delivery of logs and results,
  leader election by advisory lock; Redis loss is a degraded mode, not an outage.
- A hardened container execution plane with a seven-category failure taxonomy and retry advice.
- A server-side token proxy with validated data flow, now also resistant to cross-site posts.
- A test strategy without mocked infrastructure for the core, fault injection, and measured, analysed benchmarks with
  honest limits.

## 6. Resume bullets

See the [project summary](interview/project-summary.md#resume-bullets); in brief: designed and built a distributed
compute platform (FastAPI, PostgreSQL, Redis, Docker, Next.js) with an explainable filter-score-select scheduler,
attempt-fenced failover, hardened container execution, a token-proxy console, about 1 700 automated tests and measured
load benchmarks.

## 7. Interview talking points

Attempt-numbered fencing instead of consensus; PostgreSQL as truth and Redis as a cache; why a flat heartbeat ceiling means a
saturated resource rather than a leak; what the scheduler refuses to do and why; the CSRF finding in your own proxy; and an
honest account of what was never run against real Docker. Detail in the [interview package](interview/interview-faq.md).

## 8. Version 2 roadmap

1. **Identity and access:** operator sign-in (OIDC), per-node credentials with rotation, roles, an audit table.
2. **High availability:** several coordinators, PostgreSQL replication, node-side self-fencing or leases.
3. **Scale:** Redis-first heartbeats, batched placements, summary caching, adaptive heartbeat intervals.
4. **Observability:** `/metrics`, OpenTelemetry traces, alert rules, log shipping.
5. **Scheduling:** priority aging, tags and labels, quotas, equivalence-class skipping, optional preemption.
6. **Execution:** CI on a Docker runner, rootless Docker or gVisor, GPU runtime, artefact storage.
7. **Packaging:** agent installers and a published coordinator image, TLS termination guide.

See the [roadmap](product/roadmap.md).

## 9. System limitations

One coordinator and one database (no HA); no user authentication, static shared tokens and no TLS in the application (a
trusted private network such as a tailnet is assumed); at-least-once execution (tasks must be idempotent); strict priority
with no aging or preemption; serial placement (about 10 tasks/s); logs and metrics history in PostgreSQL; polling dashboard;
Docker daemon is root-equivalent on the host; the agent identity depends on the OS machine id; no Windows ACL on the agent
state file. Every limit has an entry in the [architecture review](architecture-review.md), the [security review](security-review.md) or
the project's known-issues register (`.claude/memory/known-issues.md`).

## 10. Production upgrade path

| Step | Change | Why first |
|------|--------|-----------|
| 1 | Put the dashboard and API behind TLS and an identity-aware proxy; add operator sign-in | The largest security gap |
| 2 | Per-node credentials and token rotation; audit log table | Limits the blast radius of one stolen token |
| 3 | Run the container e2e tests in CI on a Docker host; add rootless Docker | Closes the biggest verification gap |
| 4 | Profile the heartbeat and placement paths on a dedicated host; apply the Redis-first fast path and batched commits | Moves the measured ceilings |
| 5 | Several API workers behind a load balancer; PostgreSQL replica and backups; Redis replica | Availability |
| 6 | Metrics endpoint, traces and alerts | Operability |
| 7 | Time-series store for metrics, object storage for logs | Removes the next storage limit |

## 11. Project audit

| Area | Finding | Rating |
|------|---------|--------|
| Scope discipline | No product feature was added in this phase; changes are tests, benchmarks, docs, packaging, one security fix and a demo launcher | Good |
| Correctness | Core protocol covered by unit, integration, e2e and fault-injection tests; known at-least-once semantics documented | Good |
| Verification honesty | Gaps (Docker, multi-machine, Chromium-only, benchmark host) stated in this report, the README, the architecture review and the known-issues file | Good |
| Security | Adequate for a private network; not for the internet | Acceptable, with a clear path |
| Performance | Measured and analysed; two unexplained slowdowns listed with a profiling plan | Acceptable |
| Documentation | Complete and cross-linked; mkdocs strict passes | Good |
| Operability | Runbooks and checklist exist; no metrics endpoint or alerts | Acceptable |
| Repository hygiene | Changes are uncommitted and unpushed; commit and push were left to the owner | Action needed |

## 12. Conclusion

The v1 platform is complete, hardened and documented to the stated acceptance list, with the exceptions in section 4. The
work to do next is not more features but closing the verification gaps (real Docker, real machines, a dedicated benchmark
host) and then the production path above.
