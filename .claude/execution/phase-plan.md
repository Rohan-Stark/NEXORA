# Phase plan

Indicative beyond the next phase; the Product Manager re-plans after each phase. Scope per phase is hard.

| Phase | Name | Output | Status |
|-------|------|--------|--------|
| 0 | Foundation | Repo, memory, governance, docs, standards, infra | Complete |
| 1 | Domain modeling, database design, service contracts | Domain model, schema design, API and agent-protocol contracts, state machines, sequence diagrams, test specification, acceptance criteria; DM-0013 to DM-0022 | Complete, awaiting G1 approval |
| 2 | Coordinator core | Baseline migration, node/heartbeat/task/log services, health, recovery and scheduler port | Code delivered; final live acceptance pending |
| 3 | Agent runtime | Resource discovery, heartbeats, reconnect | Delivered (service-backed acceptance pending) |
| 4 | Scheduler and execution | Placement, Docker execution, status tracking | Planned |
| 5 | Logs and observability | Log streaming, metrics, structured logging end to end | Planned |
| 6 | Dashboard | Cluster, node, task and log views | Planned |
| 7 | Hardening and release | Security review, benchmarks, packaging, v0.1.0 | Planned |

## Phase exit criteria

A phase exits only when gates G3 and G4 pass for all its work and `memory/` reflects it.
