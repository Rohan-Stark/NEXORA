# .claude — Nexora project memory

This directory is the versioned memory and operating manual for AI contributors. It is reviewed in pull
requests like code.

## Layout

| Directory | Holds |
|-----------|-------|
| `context/` | Stable background: vision, engineering rules |
| `memory/` | Living state: current state, pending and completed work, architecture summary, risks, known issues |
| `skills/` | Per-domain rules each specialist applies before touching that domain |
| `prompts/` | Verbatim-intent record of every orchestrating prompt and its outcome |
| `architecture/` | Design-review records and architecture gate checklist |
| `decisions/` | Decision-process templates (the ledger itself is `/DECISIONS.md`) |
| `execution/` | Phase plan, per-phase execution logs, handoff checklists |

## Session protocol (mandatory for every prompt)

1. **Read** `memory/current-state.md`, `memory/pending-work.md`, `memory/risks.md`, `memory/known-issues.md`,
   and the skills for the domains the prompt touches.
2. **Plan** against `execution/phase-plan.md`. Do not start work belonging to a later phase.
3. **Gate**: confirm design approval (G1) before implementation. See `architecture/gates.md`.
4. **Work** under the rules in `context/engineering-rules.md`.
5. **Update at the end**, in the same change as the work:
   - `memory/current-state.md`, `memory/completed-work.md`, `memory/pending-work.md`
   - `memory/architecture-summary.md` if architecture changed
   - `memory/risks.md`, `memory/known-issues.md` as applicable
   - `/DECISIONS.md` for any architecture decision; `/CHANGELOG.md` for any change
   - `prompts/` log entry and `execution/` phase log
6. **Never** record secrets, tokens or personal data in this directory.

## Authority order when documents conflict

`DECISIONS.md` (accepted records) > `context/engineering-rules.md` > skills > `memory/` > chat history.
