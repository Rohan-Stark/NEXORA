# Decision process and template

The ledger is `DECISIONS.md` at the repository root, shown on the [Decisions ledger](../decisions/index.md) page.

## When a record is required

- Any choice that changes component boundaries, data ownership, protocols, security posture or the
  repository layout.
- Adding, replacing or removing a dependency from the locked stack.
- Any deviation from an existing accepted record.

## Lifecycle

1. Author drafts the record with status `Proposed`, appended at the end of the ledger with the next ID.
2. Reviewers named in the [review matrix](../organization/collaboration-workflow.md) comment on alternatives
   and tradeoffs.
3. The approver (the user, via the orchestrator) accepts or rejects. Status changes to `Accepted` or
   `Rejected`.
4. Accepted records are not edited. A change of mind is a new record that supersedes the old one; the old
   record's status becomes `Superseded by DM-NNNN`.

## Template

```markdown
## DM-NNNN — Title

- **Date:** YYYY-MM-DD
- **Status:** Proposed
- **Problem:** What forces a decision, with constraints.
- **Alternatives:** At least two real options, including doing nothing where relevant.
- **Decision:** What is chosen, stated precisely enough to be testable.
- **Tradeoffs:** What is given up and what is gained.
- **Future Impact:** What this constrains or enables; when to revisit.
```

## Quality bar

A record is rejected if its alternatives are straw men, its tradeoffs are empty, or its decision cannot be
verified by looking at the code or configuration.
