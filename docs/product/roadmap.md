# Roadmap

Phases from `.claude/execution/phase-plan.md`. Order after Phase 1 is indicative; the Product Manager
re-plans after each phase. Dates are deliberately absent.

| Phase | Name | Milestone exit |
|-------|------|----------------|
| 0 | Foundation | Repo, governance, docs, standards, infra. **Complete.** |
| 1 | Domain modeling, database design, service contracts | Design delivered; Prompt 2 authorized the coordinator slice |
| 2 | Coordinator core | Implementation delivered, including task and log intake; final service-backed acceptance pending |
| 3 | Agent runtime | Agents on Windows, Linux, macOS register, report measured resources, heartbeat, reconnect |
| 4 | Scheduler and execution | Tasks placed with explanations and executed in limited containers |
| 5 | Logs and observability | Log streaming, metrics, correlation end to end |
| 6 | Dashboard | Cluster, node, task and log views on real data |
| 7 | Hardening and release | Security review, benchmarks, packaging, `v0.1.0` |

## After the MVP (not committed)

Multi-tenancy, marketplace, AI orchestration, high-availability coordinator. See `future/`.

## Release cadence

Releases happen when a phase's exit criteria are met (see the [release model](../engineering/release-model.md)).
