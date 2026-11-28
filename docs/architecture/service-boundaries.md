# Service boundaries

## Components and allowed dependencies

```mermaid
flowchart TD
    dashboard --> shared
    coordinator --> shared
    agent --> shared
    dashboard -. HTTP .-> coordinator
    agent -. HTTP/stream .-> coordinator
```

Rules:

1. Components never import each other. Cross-component code lives in `shared/` only.
2. `shared/` contains contracts (message and data shapes, enumerations, constants) and small pure utilities
   used by at least two components. It has no I/O and no dependency on any component.
3. Dashboard talks to the coordinator over its public API only.
4. Agent talks to the coordinator over the agent-facing contract only, and always as the initiator.
5. Only the coordinator reads or writes PostgreSQL. Agents and the dashboard never touch the database.

## Coordinator modules (DM-0012)

| Module | Service | Owns (tables, stores) | Exposes to others |
|--------|---------|-----------------------|-------------------|
| `api` | | HTTP surface, authn/authz, request validation, error envelope | Nothing; it calls other modules |
| `nodes` | Node Service | `nodes` | Register, authenticate, node state, capacity snapshots |
| `heartbeats` | Heartbeat Service | `heartbeats`, Redis live state | Process heartbeats, reconcile active tasks, liveness sweeper |
| `tasks` | Task Service | `tasks`, `task_events`, `execution_results` | Task lifecycle operations, queue listing, assignment commit |
| `scheduler` | Scheduler Service | Nothing (pure placement engine plus loop) | Placement decisions |
| `logs` | Log Service | `task_logs` | Append and query |

Service inputs, outputs, dependencies and failure modes: [system design](system-design.md#services-coordinator-modules).
Table ownership and constraints: [database design](database-design.md).

Rules:

- A module accesses another module's data only through that module's interface, never its tables.
- Modules do not import another module's persistence layer.
- A state change that spans two modules (for example assignment also changes node status) runs in one
  transaction passed through the interfaces (DM-0022).
- The scheduler's placement engine has no database access; it receives a snapshot and returns a decision.
  This keeps it extractable and exhaustively unit-testable.

## Agent internal layers

| Layer | Responsibility |
|-------|----------------|
| `platform` | OS-specific differences, isolated here only |
| `collector` | Resource measurement (psutil) |
| `link` | Connection to coordinator, heartbeats, reconnect |
| `runtime` | Docker lifecycle, limits, log capture |
| `reconcile` | Align local containers with coordinator intent after restarts |

## Dashboard layers

`app/` (routes) -> `features/` (view logic per domain area) -> `components/` (presentational, shadcn/ui) and
`lib/api/` (typed client derived from shared contracts). Server state through TanStack Query only.

## Data ownership

| Data | Owner | Store |
|------|-------|-------|
| Nodes, tasks, placements, execution results, task history | Coordinator (`nodes`, `tasks`) | PostgreSQL |
| Heartbeat samples | Coordinator (`heartbeats`) | PostgreSQL |
| Logs | Coordinator (`logs`) | PostgreSQL (DM-0020) |
| Liveness signals, short-lived fan-out | Coordinator | Redis |
| Local container state | Agent | Docker daemon on the node |
