# Skill: scheduler

**Owner:** Backend Lead. **Reviewer:** Staff Engineer.

## Responsibilities

Scheduling logic, placement algorithms, load balancing.

## Rules

1. The scheduler is a decision function: `(cluster state snapshot, task requirements) -> placement or
   explicit unschedulable reason`. It does not perform I/O, which keeps it unit-testable with plain inputs.
2. Two phases, as in Kubernetes and Nomad: **filter** (hard constraints: OS, architecture, free CPU,
   memory, disk, labels, node state) then **rank** (soft preferences: bin-packing vs spreading, locality).
3. Every outcome is explainable: record why each rejected node was rejected.
4. Placement is committed transactionally in PostgreSQL. A placement is never based on Redis-only state.
5. Resource accounting uses reserved amounts (requests) not momentary utilization.
6. Scheduling must be idempotent: re-evaluating a task that is already placed does not double-place it.
7. Algorithms are chosen via a design record with the alternatives measured in `benchmarks/`.

## Done when

Deterministic given identical inputs; property tests cover filter and rank invariants; integration test
proves no double placement under concurrent evaluation on real PostgreSQL.
