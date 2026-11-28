# P-00 — Master orchestrator prompt (Phase 0)

- **Date:** 2026-11-27
- **Intent:** Establish the engineering organization, memory, governance, documentation, standards and
  infrastructure for Nexora. Foundation only.
- **In scope:** Repository setup; memory architecture; nine-role organization; skills; governance;
  documentation structure; ADR and changelog templates; testing strategy; infrastructure setup;
  installation commands; development workflow; branching and release models; coding standards; naming
  conventions; ownership rules.
- **Out of scope (hard):** APIs, database schemas, business logic, scheduler, agent runtime, dashboard
  functionality.
- **Locked inputs:** Tech stack (DM-0003), repository structure (DM-0002), core rules
  (`context/engineering-rules.md`), reference repositories (Kubernetes, Nomad, Ray, Temporal, Airflow,
  Coolify, OpenTelemetry Collector) for patterns only.
- **Stop condition:** After foundation, stop and wait for Prompt 1.
- **Outcome:** Complete. See `memory/completed-work.md` and `execution/phase-0-log.md`.
- **Source text:** Supplied by the user in chat; this record preserves its binding requirements.
