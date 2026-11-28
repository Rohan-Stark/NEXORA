# Skill: execution

**Owner:** Agent Engineer. **Reviewer:** Staff Engineer (security review required).

## Responsibilities

Docker execution, runtime isolation.

## Rules

1. Tasks run only in containers. There is no host-process execution path.
2. Containers run non-root, without `--privileged`, with all capabilities dropped unless a task contract
   explicitly allows a named capability, with a read-only root filesystem where the task permits.
3. The Docker socket is never mounted into a task container.
4. Every container has enforced CPU, memory and PID limits derived from the placement's reserved resources.
5. Network mode defaults to isolated; broader access is an explicit, audited task property.
6. Images are referenced by digest where the contract allows; pull policy and registry credentials handled
   without writing secrets to disk or logs.
7. Container identity is labeled (`nexora.task`, `nexora.execution`) so the agent can reconcile and
   garbage-collect after crashes.
8. Exit status, termination reason (`exited`, `oom_killed`, `timeout`, `image_pull_failed`, `start_failed`)
   and timings are recorded for every run.
9. Logs are streamed with bounded buffering and backpressure; truncation is explicit and recorded.

## Done when

Integration tests against a real Docker daemon cover success, non-zero exit, OOM kill, timeout,
and agent restart during execution.
