# Test strategy

Policy: DM-0007. Skill: `.claude/skills/testing_skill.md`. Owner: QA Lead.

## Principles

1. Test first: acceptance criteria are written in the design; failing tests precede implementation (G2).
2. No mocked infrastructure. Integration and end-to-end tests use real PostgreSQL, Redis and Docker.
3. No SQLite stand-in for PostgreSQL; behavior differs (locking, types, constraints).
4. Unit tests cover pure logic with explicit inputs: scheduler filter and rank, state-machine transitions,
   liveness derivation, validation.
5. Tests are deterministic and isolated; time and randomness are injected inputs.

## Levels

| Level | Marker | Scope | Infrastructure | Typical content |
|-------|--------|-------|----------------|-----------------|
| Unit | `unit` | One module, pure logic | None | Placement filtering, state transitions, parsing |
| Integration | `integration` | A component with its real dependencies | Compose PostgreSQL and Redis; Docker daemon | Repository layer against PostgreSQL, migrations up and down, agent runtime against Docker, API against a running coordinator |
| End-to-end | `e2e` | Whole stack | Coordinator, real agent(s), PostgreSQL, Redis, Docker | Register node, submit task, observe execution and logs, node loss and recovery |

Target proportion: many unit, fewer integration, few end-to-end.

## Layout

```
tests/
  unit/                    # coordinator tests; default, no backing services
  integration/             # coordinator tests; explicit opt-in
  agent/{unit,integration}/
  shared/unit/
  e2e/
```

Directories are created together with the first test that needs them. Each file starts with the marker
applied through `pytestmark`.

## Isolation

- Integration tests that touch PostgreSQL run in a dedicated database or schema per worker created
  from migrations, and dropped afterwards.
- Redis tests use a dedicated logical database or key prefix per worker and flush only their own keys.
- Docker tests label every container they create (`nexora.test=<run id>`) and remove them in teardown.

## Quality gates

| Gate | Threshold | Enforced by |
|------|-----------|-------------|
| Coverage, coordinator and agent | 85 percent line and branch | `pytest --cov`, `fail_under` in `pyproject.toml` |
| Coverage, shared | 90 percent | Same, per-package check in CI |
| Lint and format | zero findings | `ruff check`, `ruff format --check` |
| Types | zero errors | `mypy --strict` |
| Dashboard | `tsc --noEmit` and lint clean | CI from the dashboard phase |
| Docs | `mkdocs build --strict` | CI |
| Compose | `docker compose config` valid | CI |
| Flaky tests | none tolerated; fix or delete | Review |

## Required failure-mode tests (from Phase 1 onward)

Duplicate and reordered messages; agent reconnect after network loss; coordinator restart; Redis flush
without data loss; node loss with task rescheduling; Docker unavailable; OOM-killed container; task
timeout; concurrent scheduling attempts. Cancellation is deferred (DM-0016).

## Acceptance criteria format

```
Given <precondition>
When <action>
Then <observable outcome>
```

Each criterion maps to at least one named test; the mapping is part of the design document.

## Frontend

Type check and lint gate the dashboard. Browser-level tooling is not part of the locked stack; adding
it requires a decision record (see pending questions in `.claude/memory/pending-work.md`). Until then,
dashboard behavior is verified through the e2e level driving the real API, and manual verification
recorded in the pull request.

## Benchmarks

`benchmarks/` holds reproducible measurements (scheduler throughput, heartbeat ingestion, log
ingestion). Benchmarks are not pass/fail gates until baselines exist.
