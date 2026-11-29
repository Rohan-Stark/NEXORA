# Phase 7 log

2026-11-28: production hardening, end-to-end validation, benchmarking, demo readiness and packaging (Prompt 7: no new
features, no architecture changes). Decisions DM-0050 to DM-0053.

What was built:

- `tests/cluster_support.py` and `tests/e2e/<scenario>/`: registration, heartbeat, scheduler, execution, failover,
  dashboard, multi-node and full-workflow scenarios, plus fault injection (coordinator outage, Redis down, Docker
  unavailable, network blackhole and reset) on a real coordinator, PostgreSQL, Redis and agent processes.
- `benchmarks/`: system benchmark suites, in-process scheduler benchmark, chart and report generator, written
  analysis per suite, reports in `benchmarks/reports/`.
- `scripts/dev_cluster.py` (whole cluster on one machine, simulated nodes that rehearse tasks) and
  `dashboard/scripts/capture-screenshots.mjs` (docs/images).
- Dashboard proxy CSRF hardening (security finding S-01, DM-0052).
- Docs: README, security review, architecture review, observability checklist, runbooks, deployment, scheduler and
  dashboard chapters, interview package, demo script, benchmark reports page, final report; open-source files.

Findings while validating (all fixed unless listed in known issues):

- Several agents on one computer are ONE node (identity from the OS machine id): tests and the launcher use a wrapper that
  forces a generated identity.
- A blocking `agent.stop()` inside an async test freezes the in-process coordinator; the agent's last heartbeat then times
  out. Blocking calls run in a thread (also fixed in the pre-existing `test_agent_e2e.py`).
- Host memory pressure made the scheduler refuse 256 MiB tasks (`insufficient_memory`, `node_overloaded`): e2e and
  benchmark tasks request 16 MiB. This is correct scheduler behaviour, not a bug.
- Windows virtual-environment launcher is a parent process of the real interpreter: benchmark CPU and memory are metered
  over the process tree.
- Load-aware scoring sends 0.1-core tasks to one node; the multi-node spread test uses 1-core tasks.
- Security review: the unauthenticated dashboard proxy accepted cross-site form posts (S-01, fixed); the agent does NOT store
  its node token (DM-0028) and the review was corrected; Windows state-file ACL is a gap (S-09).
- Benchmark results: see `benchmarks/reports/` and docs/testing/benchmark-reports.md. Unexplained: placement slowdown
  behind a 5 000-task backlog (KI-22), start latency growth with concurrency (KI-23).

Not verified: a real Docker daemon (none here), browsers other than Chromium, a dedicated benchmark host, a real
multi-machine tailnet, GPUs, long soak, a hosted CI run.
