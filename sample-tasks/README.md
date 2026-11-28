# sample-tasks

Real, runnable workloads used to exercise the platform in manual and end-to-end tests: for example a
CPU-bound job, a memory-hungry job, a long-running job with streaming output, a job that exits non-zero,
and a job that exceeds its limits.

- **Owner:** Agent Engineer. **Reviewer:** QA Lead.
- Each sample is a self-contained directory with a Dockerfile (or public image reference), the task
  definition in the format approved in Phase 1, and a README stating the expected outcome.
- Samples do real work. They are not fake outputs standing in for execution.
- **Status:** empty until the task contract exists.
