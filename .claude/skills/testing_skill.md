# Skill: testing

**Owner:** QA Lead. **Reviewer:** Staff Engineer.

## Responsibilities

Testing standards, acceptance tests.

## Rules

1. Test first: acceptance criteria are written in the design, then failing tests, then implementation (G2).
2. Pyramid: many unit tests of pure logic, integration tests against real PostgreSQL, Redis and Docker,
   few end-to-end tests of full flows (DM-0007).
3. No mocked infrastructure, no SQLite stand-in for PostgreSQL, no hand-rolled fake servers.
4. Tests are deterministic. Time, randomness and ordering are controlled inputs; sleeps to "wait for
   things" are replaced by polling with a deadline.
5. Each test owns its data and cleans up; tests run in any order and in parallel-safe isolation
   (separate schema or database per worker).
6. Markers: `unit`, `integration`, `e2e` (strict markers are enforced).
7. Coverage gate: 85 percent line and branch for coordinator and agent, 90 percent for shared.
   Coverage is a floor, not a goal; critical paths need explicit failure-mode tests.
8. Every bug fix starts with a failing regression test.
9. Test names state behavior: `test_<unit>_<condition>_<expected>`.

## Done when

`pytest` passes locally and in CI; gate thresholds are met; flaky tests are fixed or removed, never
retried into passing.
