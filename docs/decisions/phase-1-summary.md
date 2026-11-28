# Phase 1 design summary

Where the Phase 1 brief's requirements landed, and where the design deliberately departs from the brief.
Full records are in the [ledger](index.md) (DM-0013 to DM-0022). All are `Proposed` until the user
approves gate G1.

## Deliverable map

| Brief item | Location |
|------------|----------|
| Bounded contexts, core entities | [Domain model](../architecture/domain-model.md) |
| ER diagram, tables, indexes, constraints, foreign keys | [Database design](../architecture/database-design.md) |
| State machines | [State machines](../architecture/state-machines.md) |
| Service boundaries, failure modes | [System design](../architecture/system-design.md) |
| API and DTO contracts, error codes | [API contracts](../architecture/api-contracts.md) |
| Scheduler | [Scheduler design](../architecture/scheduler-design.md) |
| Sequence diagrams | [Sequence diagrams](../architecture/sequence-diagrams.md) |
| Test design | [Test specification](../testing/test-specification.md) |
| Acceptance criteria | [Acceptance criteria](../testing/acceptance-criteria.md) |

## Departures from the brief

| Brief | Design | Why | Record |
|-------|--------|-----|--------|
| Node state `REGISTERING` in the example lifecycle | Not a state | Registration is atomic; no observable intermediate exists | DM-0015 |
| `BUSY` undefined | At least one `assigned` or `running` task; maintained transactionally | Needed a precise, testable meaning | DM-0015 |
| Ten endpoints | Ten kept verbatim, plus `POST /tasks/{id}/started` and `POST /tasks/{id}/result` | Agent-initiated connectivity (DM-0010) leaves no other way to report progress; delivery rides on the heartbeat response | DM-0013, DM-0021 |
| Five tables | Six: `task_events` added | State history, placement explanations and loss handling need it | DM-0018 |
| `required_resources` property | Typed `req_*` columns, one object in the API | Summable and constrainable | DM-0018 |
| Property names `ram_total`, `duration`, `last_seen`, `*_usage`, `timestamp` | Unit-suffixed and `_at` names | Project naming conventions | DM-0018 |
| Task without `image` | `image` added | A Docker task cannot run without one | DM-0018 |
| Uppercase states (`ONLINE`, `CREATED`) | Lowercase values | Project naming conventions | DM-0021 |
| `CREATED` then `QUEUED` | Both kept; `created` is never observable because the transition is in the submission transaction | Keeps submission and admission as separate recorded steps | DM-0016 |
| Task `FAILED` only | `failed` with a `termination_reason` on the result | Distinguish exit, OOM, timeout, pull failure, loss | DM-0016 |
| Heartbeat table written per heartbeat (implied) | Sampled every 30 s; live state in Redis | Heartbeats are the highest-rate write; DM-0011 | DM-0017 |
| Cluster drain and node removal (Phase 0 MVP scope) | Deferred | Not in the Phase 1 MVP list | MVP scope |
| Cancellation | Deferred | Not in the Phase 1 MVP list | DM-0016 |

## Phase 0 documents amended in Phase 1

DM-0012 (module names), DM-0010 (tradeoff text), service boundaries, MVP scope, roadmap, testing
strategy, and the coordinator skill. Each amendment is recorded in the changelog.
