# Phase 5 log

2026-11-28: built the execution plane (DM-0038 to DM-0044): DockerClient seam and SDK client, image manager,
container builder and security policy, lifecycle, cleanup and sweep, log capture, monitor, watchdog, failure
categories, result collector, execution manager and runtime wiring; coordinator migration `0003` and result
schema; agent defaults flipped to Docker and container-runtime-required placement.

No Docker on the development PC: verified against a mocked SDK and an in-memory runtime with real subprocesses,
plus real PostgreSQL and Redis for the coordinator side. The e2e tests for a real daemon are written and skip.

Findings: a cancelled supervisor that never ran its first step needs a done-callback to clean up; results must
be persisted when queued (the outbox only persisted after a failed delivery); a running fake subprocess left at
loop teardown hangs on Windows; the host's own memory pressure can make the scheduler (correctly) refuse
placements, so integration tests use small tasks and no overload filter.

Result: full suite (unit, integration, e2e against real PostgreSQL and Redis) 1660 passed, 8 skipped (real-Docker e2e), combined coverage 92.82 %. The first run had 4 failures: the readiness check still expected migration 0002 (fixed: SCHEMA_REVISION constant plus a test against the Alembic head) and two agent e2e scenarios that timed out on heartbeats while this 4 GiB machine was under memory pressure (passed on rerun).
