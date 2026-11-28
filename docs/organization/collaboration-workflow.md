# Collaboration workflow

## Lifecycle of a unit of work

```mermaid
flowchart LR
    A[Product Manager: scope] --> B[Owning role: design]
    B --> C[Cross-role review]
    C --> D{G1 approved?}
    D -- no --> B
    D -- yes --> E[QA Lead + owner: tests first, G2]
    E --> F[Owner: implement, G3]
    F --> G[Docs, changelog, memory, G4]
```

1. **Scope:** the Product Manager confirms the work belongs to the current phase and states acceptance
   criteria.
2. **Design:** the owning role writes the design (and DECISIONS.md record if architecture changes).
3. **Review:** reviewers per the matrix below record findings using the design review template.
4. **Approval (G1):** the orchestrator verifies the checklist; the user approves `Proposed` records.
5. **Tests first (G2):** QA Lead and the owner write failing tests for each acceptance criterion.
6. **Implementation (G3):** the owner makes tests pass, within the coding standards.
7. **Close (G4):** documentation, CHANGELOG, `.claude/memory/` and DECISIONS.md updated; PR merged.

## Review matrix

| Work touching | Required reviewers |
|---------------|--------------------|
| Coordinator, database, API contracts | Staff Engineer, Agent Engineer (consumer), QA Lead |
| Agent, execution | Staff Engineer (security), Backend Lead, QA Lead |
| Dashboard | Backend Lead (contracts), QA Lead |
| `shared/` contracts | Staff Engineer, Backend Lead, Agent Engineer, Frontend Lead |
| Infrastructure, CI | Platform Engineer, QA Lead |
| Logging, metrics | Backend Lead, Agent Engineer |
| Docs and standards | Staff Engineer |

## Conflict resolution

1. Roles state positions with evidence (benchmark, failure mode, requirement).
2. Orchestrator applies the decision rights in the organization page.
3. If still unresolved, the orchestrator records both options as `Proposed` alternatives in DECISIONS.md
   and asks the user. No implementation proceeds on the contested point.

## Handoffs

Every handoff between roles is a written artifact: a design, a contract in `shared/`, or a test. Verbal
or implicit agreements are not valid. Memory files in `.claude/memory/` carry state between sessions.
