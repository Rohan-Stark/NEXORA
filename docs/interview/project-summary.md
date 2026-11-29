# Project summary

Nexora (developed under the working name DevMesh) is a distributed compute platform that turns the Windows, Linux and
macOS machines you already own into one scheduled, observable compute fabric.

## The 30-second version

"I built a distributed task platform for heterogeneous machines. An agent on each laptop, desktop or GPU box registers its
hardware and heartbeats to a FastAPI coordinator. When you submit a task, a scheduler filters nodes by hard requirements
such as OS, memory and GPU, scores the rest, picks one, and stores why. The agent runs the task in a locked-down Docker
container and streams logs and the result back; if a node dies, the work moves to another. A Next.js console shows all of
it live. It has about 1 700 Python tests, a whole-system end-to-end suite that boots real agents, and benchmarks with
measured bottlenecks."

## The 2-minute version

**Problem.** A tailnet of personal machines is real compute that sits idle, and Kubernetes is the wrong tool: it wants
uniform Linux nodes and a team to operate it. I wanted the smallest system that places work well across unlike machines,
explains its choices, and survives machines coming and going.

**Design.** A modular-monolith coordinator (FastAPI, PostgreSQL as the source of truth, Redis as a disposable live-state
cache), an agent per node that only makes outbound connections, and a dashboard whose server-side proxy keeps the operator
token away from the browser. Work is delivered inside heartbeat responses, so nodes need no open ports.

**The interesting parts.**
- **Scheduling that explains itself.** Hard filters, then weighted scoring (CPU, memory, GPU, health, failure history), then
  deterministic selection, with reserved-resource accounting so capacity is never double-booked. Every decision, including
  "no node fits", is stored with per-node reasons.
- **Correctness under failure.** Task attempts are numbered; reports are fenced by attempt; failover returns assigned tasks
  at once and running tasks after a grace period. Agents queue results and logs durably and replay them in order.
- **Execution safety.** No network, read-only root, non-root, capabilities dropped, limits, watchdog, guaranteed cleanup.
- **Evidence.** Fault-injection tests (coordinator outage, Redis down, Docker unavailable, network blackhole and reset),
  a full-workflow test that kills an agent mid-task and checks the task finishes elsewhere, and benchmarks with honest limits.

**Result.** It runs a cluster from one command, passes its whole suite, and I can say where it breaks: one coordinator
absorbs about 65–79 heartbeats per second on a small loaded laptop (roughly 350 nodes), and placement throughput is about 10
tasks per second serial.

## The 5-minute version

1. **Context (30 s).** Heterogeneous personal fleet, no Kubernetes, goal: explainable placement and visible operations.
2. **Architecture (60 s).** Draw the picture from the [walkthrough](architecture-walkthrough.md): agents dial out; coordinator
   with scheduler, failover and sweeper; PostgreSQL truth, Redis cache; dashboard proxy.
3. **A task's life (90 s).** Submit (idempotent) to queued; scheduler snapshot, filter, score, select, commit to assigned with an
   explanation; heartbeat delivers it; agent runs it hardened; logs stream; result reported with a failure category; coordinator
   owns retries.
4. **Failure (60 s).** Node crash, coordinator outage, Redis loss, Docker loss, network faults: what each does and the test
   that proves it. Attempt fencing is the key idea.
5. **Measurements and honesty (60 s).** Benchmarks: registration about 59/s, heartbeat ceiling about 70/s, serial placement
   about 10/s, algorithm 60–80 microseconds per node. Limits: no user auth, one coordinator, Docker engine untested against a
   real daemon on my machine, benchmark machine shared with the load generator.

## Technical achievements

- Deterministic, explainable scheduler with a pure placement engine and a stored explanation for every decision.
- Failure-safe protocol: attempt fencing, idempotent submission, ordered durable delivery, leader election by advisory lock.
- Hardened container execution plane with a seven-category failure taxonomy and retry advice.
- Cross-platform agent (Windows, Linux, macOS) with graceful degradation of every probe.
- Operations console with a server-side token proxy, schema-validated data, accessibility checks and 99.7 % component coverage.
- Test pyramid with no mocked infrastructure: real PostgreSQL, Redis, uvicorn and agent processes in the end-to-end suite.
- Measured performance with load tooling and written bottleneck analysis; a security review with nine findings, one fixed.

## Resume bullets

- Designed and built **Nexora**, a distributed compute platform (FastAPI, PostgreSQL, Redis, Docker, Next.js) that schedules
  containerised tasks across Windows, Linux and macOS machines with stored, explainable placement decisions.
- Implemented a **filter-score-select scheduler** (about 70 µs per node) with reserved-resource accounting, strict priority and
  automatic failover using attempt-numbered fencing to prevent double execution.
- Built a **cross-platform agent** with durable ordered delivery of logs and results, hardened Docker execution (no network,
  read-only, non-root, capability-dropped) and a failure taxonomy with retry advice.
- Delivered an **operations console** (Next.js 15, TypeScript, TanStack Query, Zod) with a server-side token proxy, 192 component
  tests at 99.7 % coverage and Playwright/axe end-to-end tests.
- Established **production-readiness evidence**: about 1 700 automated tests, a whole-system e2e harness that boots real agents,
  fault-injection tests (coordinator, Redis, Docker, network), load benchmarks with bottleneck analysis, and a security review.

## Interview talking points

- *Choose one hard decision and defend it:* attempt-numbered fencing instead of consensus; or Redis as a cache rather than state.
- *Say what you measured and what you did not:* the heartbeat ceiling is flat (a saturated resource), and the 5 000-task
  placement slowdown has not been profiled.
- *Show that you found problems:* a CSRF gap in the dashboard proxy found in the security review and fixed; agents on one PC
  collapsing to one node because identity comes from the machine id.
- *Show scope discipline:* no authentication, no HA, no Kubernetes on purpose; each has a stated upgrade path.

## Where to go next

[Architecture walkthrough](architecture-walkthrough.md), [technical decisions](technical-decisions.md), the
[FAQ](interview-faq.md), the [benchmark reports](../testing/benchmark-reports.md) and the [demo script](../demo/demo-script.md).
