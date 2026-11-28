# AI orchestration (deferred)

**Goal:** planners or agents decompose goals into tasks, submit them, observe results and adapt.

**Needs eventually:** a task model with dependencies and structured outputs, event subscriptions, and
programmatic access with scoped credentials.

**Constraints now:**

- Every operation available in the dashboard is available through the public API; the dashboard has no
  private capabilities.
- Task requirements, constraints and labels are structured data, not free text.
- Task and execution outcomes are machine-readable (termination reason, exit status, timings).

**Not built:** planners, workflows, dependency graphs.
