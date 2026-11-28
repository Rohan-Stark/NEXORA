# Multi-tenancy (deferred)

**Goal:** several isolated owners (teams or organizations) share one cluster.

**Needs eventually:** tenant identity, per-tenant authorization, quotas, isolated visibility of nodes,
tasks and logs, per-tenant audit.

**Constraints now:**

- Every persistent entity carries an ownership scope from the first schema (Phase 1), even if there is
  only one owner at first.
- No code path assumes one global owner; queries are always scoped.
- Authentication in Phase 1 identifies a principal and its scope, not only "an authenticated caller".

**Not built:** tenant management, quotas, isolation enforcement beyond the single scope.
