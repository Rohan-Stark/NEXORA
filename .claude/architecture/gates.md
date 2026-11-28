# Gates

Defined in full in `docs/engineering/development-workflow.md`. Summary used as a checklist.

| Gate | Name | Passes when |
|------|------|-------------|
| G0 | Foundation | Layout, memory, governance, docs, CI exist (Phase 0) |
| G1 | Design approved | Design doc written; contracts defined; alternatives recorded; DECISIONS.md updated if architecture changed; cross-role review done; user approval given |
| G2 | Tests first | Acceptance criteria listed; failing tests written for them; test plan reviewed by QA Lead |
| G3 | Implemented | Tests green, coverage thresholds met, lint and type checks clean, CI green, no TODO or stubs |
| G4 | Closed | Docs, CHANGELOG, memory and DECISIONS updated; PR merged |

## Design review record

For each G1 review, copy `../decisions/design-review-template.md` into this directory as
`NNNN-<topic>.md`.

| Review | Topic | Result |
|--------|-------|--------|
| 0001 | Phase 1 domain design, database, contracts | Prompt 2 authorized the coordinator implementation; no authorization inferred for later phases |

Phase 2: service-backed tests, combined coverage and hosted CI must still be verified for G3. Neither
release approval nor G4 (merged PR) is claimed by this offline handoff.
