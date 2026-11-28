# future

Documentation of deferred capabilities. Contains no code. An item leaves this directory only through
an accepted DECISIONS.md record that adds it to a phase plan.

- **Owner:** Staff Engineer. **Reviewer:** Product Manager.

| Document | Capability | Constraint on today's design |
|----------|------------|------------------------------|
| [multi-tenancy.md](multi-tenancy.md) | Multiple isolated owners on one cluster | Ownership scope on every entity from the first schema |
| [marketplace.md](marketplace.md) | Offering and consuming compute across owners | Node owner and task submitter are separate concepts |
| [ai-orchestration.md](ai-orchestration.md) | Automated planning and submission of work | Everything is operable through the public API |
