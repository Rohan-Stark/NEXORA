# Scheduler summary

Code: `coordinator/services/scheduler/`. Docs: `docs/architecture/scheduler-design.md`, `placement-engine.md`,
`failover-strategy.md`, `docs/api/scheduler.md`, `docs/testing/benchmarks.md`. Decisions DM-0033 to DM-0037.

- **Pipeline:** `FilterChain` (all filters always run) -> `ScoringEngine` (CPU 30, RAM 30, GPU 25, health 10,
  failures 5; `spread` default, `pack` optional) -> `HighestScoreSelector` (deterministic ties) ->
  `ExplainabilityEngine`. `DefaultPlacementEngine` is pure; `SchedulerService` owns I/O.
- **Commit:** advisory-lock leader (`0x44564D04`), FIFO per scope, `TaskService.assign` re-validates under the
  node lock; history in `placement_history`, facts in `scheduler_events`.
- **Failover:** silent/offline node -> task back to `queued` with reason `reassigning`; failed node excluded
  300 s; running tasks wait for 120 s of silence.
- **Rules to keep:** filter chain and `domain.capacity.placement_violations` must agree (parity test);
  the unschedulable decision is stored only when its signature changes; decisions are ordered by clock time, so
  tests with a ManualClock must advance it between decisions.
- **Not enforced:** tags, priority, estimated runtime (DM-0037). Docker filter off by default (DM-0034).
