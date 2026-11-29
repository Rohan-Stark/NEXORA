# Risks

| ID | Risk | Likelihood | Impact | Mitigation | Owner |
|----|------|-----------|--------|-----------|-------|
| R-01 | Docker-socket access on nodes lets a task escape to the host | Medium | High | Run containers unprivileged, no socket mount into tasks, resource limits, execution threat model before agent phase | Agent Engineer |
| R-02 | Untrusted or spoofed nodes join the cluster | Medium | High | Node authentication in Prompt 1 contracts; no unauthenticated registration | Backend Lead |
| R-03 | Python footprint and packaging on Windows/macOS nodes | Medium | Medium | Packaging decision record before agent phase; test on all three OS in CI matrix when feasible | Agent Engineer |
| R-04 | Heterogeneous, intermittent devices (sleep, network change) cause false failure detection | High | Medium | Liveness model with grace periods and explicit node states, designed in Prompt 1 | Staff Engineer |
| R-05 | Redis treated as authoritative by accident | Low | High | DM-0011; test that flushing Redis loses no tasks | QA Lead |
| R-06 | Stack lacks a metrics/observability backend | Medium | Medium | Decision record before the observability phase | Platform Engineer |
| R-07 | Local Python 3.11 is below the locked 3.12+ | Certain (on this machine) | Low | Install 3.12+ before any code phase; CI uses 3.12 | DevOps Engineer |
| R-08 | Scope creep into future/ items | Medium | Medium | PM scope gate; `future/` holds docs only | Product Manager |
| R-09 | Memory files drift from reality | Medium | Medium | Memory update is part of definition of done; PR review checks it | Orchestrator |
| R-10 | MkDocs Material announces end of life on 2027-05-05 (build warning observed 2026-11-27); critical fixes continue until then. Docs stack is locked (DM-0003) | Certain | Low | Plan a docs-toolchain decision record (Zensical is named as successor) before the Phase 7 release | Technical Writer |
| R-11 | GPU detection: only NVIDIA via `nvidia-smi` is supported; Docker GPU passthrough needs the NVIDIA container runtime; Metal and others report no GPU | High | Medium | DM-0019 limits MVP scope; E2E GPU test is hardware-conditional | Agent Engineer |
| R-12 | Dispatch latency up to one heartbeat interval (5 s) and 45 s to 50 s offline detection | Certain | Low | Documented parameters (DM-0013, DM-0017); long-poll on the same endpoint if needed | Backend Lead |
| R-13 | Default at-most-once makes a lost running task fail; users may expect automatic recovery | Medium | Medium | Opt-in `max_attempts`; documented in API and dashboard (DM-0016) | Product Manager |
| R-14 | Reservation-based scheduling ignores non-Nexora load on user machines | Medium | Medium | Overload filter at 95 % measured usage; revisit with measured-aware scoring | Staff Engineer |
| R-15 | Single static operator token: no per-user identity or audit | Medium | Low | Accepted for MVP (DM-0014); replaced alongside multi-tenancy | Backend Lead |
| R-16 | Plain HTTP between agent and coordinator; tokens are only protected by the Tailscale tunnel or loopback | Medium | High | Do not expose the coordinator beyond the tailnet; TLS termination decision before any wider exposure | DevOps Engineer |
| R-17 | Agent local state: the node token is not persisted (DM-0028); `state.json` holds identity, undelivered reports and log batches, owner-only on POSIX | Low | Low | Atomic writes, instance lock, schema version; revisit if secrets must be stored | Agent Engineer |
| R-18 | Host-process execution: a task runs with the agent's rights; the loopback health endpoint is readable by local users | Medium | High | Run the agent under a restricted account; the endpoint exposes only state and counters (DM-0027, DM-0030); containers replace host execution | Agent Engineer |
| R-19 | A long coordinator outage drops the oldest pending log entries beyond the cap | Low | Low | Cap is configurable, loss is counted and logged (DM-0029) | Agent Engineer |

| R-12 | Scoring weights are judgement, not tuned on real workloads | Medium | Medium | Weights are configurable; every component is in the stored explanation; revisit with production data | Staff Engineer |
| R-13 | A running task moved by failover may have partly executed on the old node | Medium | Medium | Grace period before moving running tasks; attempt fencing; document that tasks must be idempotent | Backend Lead |

| R-14 | The Docker daemon is root on the node; whoever controls the agent's Docker access controls the node | Medium | High | Containers never get the socket or host mounts; allow-listed images; run the agent under a dedicated account; consider a sandboxed runtime for untrusted tasks | Platform Engineer |
| R-15 | Real-Docker behaviour is unverified (KI-11) | High | Medium | Run the Docker e2e suite on a Docker host before relying on Phase 5; add it to CI | QA Lead |
| R-16 | An unauthenticated dashboard exposes operator actions (submit tasks) to anyone who can reach it | Medium | High | Bind to a trusted network; the proxy allow-lists operations and keeps the token server-side; operator login is the next step | Frontend Lead |
| R-17 | The dashboard's strict response schemas reject a coordinator that adds values the UI does not know | Medium | Low | Contract-mismatch errors name the field; generate schemas from OpenAPI later | Frontend Lead |
