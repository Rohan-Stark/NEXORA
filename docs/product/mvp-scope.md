# MVP scope

## Definition

The MVP is demonstrable when an operator can, on real machines:

1. Start the coordinator and backing services.
2. Install the agent on at least two machines running different operating systems; each registers and
   shows measured resources.
3. Observe node state change when a machine sleeps or loses network, and recover when it returns.
4. Submit a task (container image, command, resource requirements) and see it placed on a suitable node,
   with a recorded reason.
5. See the task executed in a resource-limited container, with live logs and a final status.
6. View all of the above in the dashboard: cluster overview, node list and detail, task list and detail,
   logs.
7. Run the automated test suite, including integration and end-to-end tests, green in CI.

## In scope

Node registration and authentication; resource discovery; heartbeats and liveness; scheduler (filter
and rank); remote execution in Docker; logs; basic monitoring; cluster management (list and inspect
nodes and tasks); structured logging. GPU-aware placement for a single NVIDIA GPU per node.

## Out of scope for MVP

Marketplace, AI orchestration, multi-tenancy, billing, multi-GPU and non-NVIDIA GPU scheduling, task
cancellation, node drain and removal, multi-region control plane,
high-availability coordinator, custom scheduler plugins, non-Docker runtimes.

Each deferred item has a note in `future/` and a constraint on current design in the
[architecture overview](../architecture/overview.md).

## Scope control

Anything not listed above needs a Product Manager decision and, if it affects architecture, a DECISIONS.md
record before work starts.
