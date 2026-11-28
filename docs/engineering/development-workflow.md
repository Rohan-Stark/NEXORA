# Development workflow

## Gates

| Gate | Name | Passes when |
|------|------|-------------|
| G0 | Foundation | Layout, memory, governance, docs and CI exist (Phase 0) |
| G1 | Design approved | Design written; contracts defined; alternatives recorded; DECISIONS.md updated if architecture changed; reviewers per matrix signed off; user approved `Proposed` records |
| G2 | Tests first | Acceptance criteria listed; failing tests exist for each; QA Lead reviewed |
| G3 | Implemented | Tests green; coverage gate met; `ruff`, `mypy` (and `tsc`, lint for dashboard) clean; CI green; no TODO or stubs |
| G4 | Closed | Docs, CHANGELOG, memory, DECISIONS updated; PR merged |

## Daily loop

1. Pull `main`, create a branch (see [branching model](branching-model.md)).
2. Read the design and failing tests for the work item.
3. Implement in small commits using Conventional Commits.
4. Run the local checks:

   ```powershell
   ruff check .
   ruff format --check .
   mypy .
   pytest -m "unit"
   pytest -m "integration"        # requires: docker compose up -d
   mkdocs build --strict
   ```

5. Update CHANGELOG (`Unreleased`), docs, and `.claude/memory/`.
6. Open a pull request using the template. Squash merge after CI is green and reviewers approve.

## Pull request requirements

- Linked design or decision record for anything architectural.
- Tests for every behavior change; regression test for every bug fix.
- CHANGELOG entry; docs updated; memory updated.
- No unrelated changes; no commented-out code; no TODO markers.

## Handling secrets

Secrets live in `.env` (ignored). Nothing secret appears in code, tests, logs, docs or `.claude/`.

## Handling scope

Work not in the current phase plan is recorded in `.claude/memory/pending-work.md`, not started.
