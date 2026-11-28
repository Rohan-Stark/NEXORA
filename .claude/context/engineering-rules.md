# Engineering rules

These come from the master brief and are binding on every contributor and AI agent.

## Prohibited

- Mock data, fake APIs, placeholder business logic, fake dashboards.
- Hero sections, landing pages, generated filler content.
- TODO implementations and stub methods. If something is not ready, it is not committed.
- Over-engineering and unnecessary dependencies. A dependency outside the locked stack needs a
  DECISIONS.md record (DM-0003).

## Required

- Architecture first, documentation first, test first.
- Production, scalability and maintainability mindset.
- Every decision documented in `/DECISIONS.md`, with alternatives and tradeoffs.
- Every feature tested (see `docs/testing/strategy.md`).
- Every change recorded in `/CHANGELOG.md` (Added, Changed, Removed, Fixed).
- No implementation before the design is approved (gates in `architecture/gates.md`).
- The repository layout is frozen (DM-0002).

## Interpretation notes

- "No mock data" applies to product code, seed data, dashboards and tests. Tests use real PostgreSQL,
  Redis and Docker (DM-0007). Test inputs are explicit values constructed for the case, not mocked
  collaborators.
- Reference repositories are studied for patterns only. No code is copied from them.
- Phase boundaries are hard: Phase 0 contains no APIs, schemas, business logic, scheduler, agent runtime
  or dashboard functionality.
