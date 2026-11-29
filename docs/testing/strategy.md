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

## Container runtime tests (Phase 5)

The agent reaches Docker only through `DockerClient`, which gives three levels of test without hiding the
daemon's real behaviour:

| Level | What runs | Where |
|-------|-----------|-------|
| SDK translation | `SdkDockerClient` against a mocked SDK: the exact create, pull, stop, kill, log and stats calls and the error mapping | `tests/unit/test_agent_docker_client.py` |
| Engine, logs, cleanup, watchdog, whole agent | `FakeDockerClient` (`tests/docker_fake.py`): in-memory containers whose commands run as real subprocesses; faults are switches (pull errors, a daemon that disappears, broken log streams, containers that ignore stop) | `tests/unit/test_agent_docker_*.py`, `tests/integration/test_docker_execution.py` (real coordinator) |
| Real daemon | a separate agent process, real images and containers, security probe from inside a container | `tests/e2e/test_docker_e2e.py` (marker `docker`; skipped when no daemon is reachable) |

The first two levels run everywhere; the third needs a Docker host and registry access and is the only proof
that the SDK calls do what Docker does. Every real-daemon test asserts that no `nexora.managed` container remains.

## Dashboard tests (Phase 6)

The console is tested at three levels (DM-0049):

| Level | Tool | What it proves |
|-------|------|----------------|
| Unit and component | Vitest, Testing Library | Formatting, the proxy allow-list, the service layer against Mock Service Worker, form conversion, incremental log reading, every design-system component and state |
| View integration | Vitest, Mock Service Worker | Each page renders contract-shaped data, sends the filters it claims to, and shows empty, loading and error states; coverage gate 80 % lines, 75 % branches |
| End to end | Playwright, axe | The production build against a real coordinator, PostgreSQL and Redis, seeded through the public API; filters, forms, logs, explanations, failure handling, token confinement, accessibility and page-readiness budgets (dashboard 2 s, other pages 500 ms, median of five warm loads) |

Mocking is confined to the browser-side error paths (a 503, a refused connection, a response that breaks the contract); every success path runs against the real coordinator.
