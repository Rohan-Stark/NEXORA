# Five-minute demo script

A rehearsed walkthrough of the complete platform. It works two ways: with **real machines** (a Windows laptop, a Linux box,
a Mac, ideally one with a GPU, all on one tailnet) or with the **rehearsal cluster** (one laptop, one real agent plus three
simulated nodes). The words are the same; only the node names change. Say which one you are using; do not pass simulated
nodes off as real ones.

## Before you start (not part of the five minutes)

| Step | Command |
|------|---------|
| Fresh services | `docker compose down -v && docker compose up -d` (a clean database means no stale nodes) |
| Build the dashboard once | `cd dashboard && npm ci && npm run build` |
| Rehearsal cluster | `python scripts/dev_cluster.py --simulated-nodes 3` (add `--engine local` if there is no Docker) |
| Real cluster | Start the coordinator and dashboard on the control host, then `python -m nexora_agent` on each machine with `NEXORA_AGENT_COORDINATOR_URL` and `NEXORA_AGENT_JOIN_TOKEN` |
| Operator token | Printed by the launcher; export it as `OPERATOR_TOKEN` |
| Open | <http://127.0.0.1:3000/dashboard> in a browser at 1440 px wide |

Check once, before the audience arrives: **Nodes** shows every machine `online`, and a trivial task succeeds.

## The script

### 0:00 The dashboard (30 s)

*Open the Dashboard.* "This is one fleet: nodes online, tasks running, queued, succeeded, capacity reserved and available.
Everything here comes from one aggregated read that refreshes every few seconds." Point at the utilisation and capacity
charts.

### 0:30 The nodes (45 s)

*Open Nodes.* "Each of these is an agent on a real machine. It discovered its own hardware: operating system, cores, memory,
GPU, whether Docker works. Windows, Linux and macOS are first-class. The agent only makes outbound calls, so none of these
machines opened a port." *Open one node.* "Live CPU and memory, what is reserved by tasks, and its history."

### 1:15 Submit a GPU task (45 s)

*Tasks, New task.* Name `train-model`, image `python:3.12-alpine`, command `python -c "print('training')"`, tick **GPU
required**, priority 80, **Submit**. "The submission is idempotent: a double click makes one task."
(CLI alternative: `curl -X POST ... -d '{"name":"train-model", ..., "required_resources":{"gpu":true}}'`.)

### 2:00 The placement decision (60 s)

*Task detail, Placement panel.* "The scheduler considered every node. It rejected the ones without a GPU, with the reason
`gpu_required`, rejected an overloaded one, and scored what was left on CPU, memory, GPU and health. This explanation is
stored, so you can ask 'why did it run there?' next week." *Open Scheduler for the strategy, weights and decision history.*
"Decisions are deterministic: same cluster, same task, same answer."

### 3:00 Execution and streaming logs (60 s)

*Stay on task detail; the status moves `assigned`, `running`.* "The agent received the work on its heartbeat, checked the image against its policy, and runs it in a hardened container: no network, read-only filesystem, non-root, capabilities dropped, CPU and memory
limited." *Open the log view.* "Logs stream back as they are produced and survive a network drop: the agent queues them and
delivers in order."

### 4:00 Completion and result (30 s)

"`success`, exit code, duration, the node it ran on. A failure would show a category and a retry recommendation."
*Open Tasks.* "Everything we just did is filterable history."

### 4:30 Failover (30 s)

"What if the node dies?" Stop the agent that is running a longer task (`Ctrl-C`, or pull the network cable). The node turns
`offline`; the task returns to the queue and is placed on another node, and the **Scheduler** page records the new decision
with the failed node excluded. "Attempts are numbered, so a late report from the dead node cannot corrupt the result."
Skip this live if time is short; show the recorded run instead (`pytest tests/e2e/failover_flow -m e2e`).

## What to say if asked

| Question | Answer in one line |
|----------|--------------------|
| Why not Kubernetes? | The fleet is heterogeneous and personal; Kubernetes wants homogeneous Linux nodes and a team to run it |
| Is this secure? | For a private network: hashed node tokens, hardened containers, a server-side token proxy. It has no user login yet |
| How big can it go? | Measured: about 65-79 heartbeats/s on a small loaded machine, roughly 350 nodes; see the benchmark reports |
| What if the coordinator dies? | Agents keep running tasks and queue results; everything is delivered after it returns |

## Fallbacks

| Problem | Do this |
|---------|---------|
| No GPU machine | Use the rehearsal cluster's simulated GPU node, and say it is simulated |
| Docker not available on the demo machine | Start with `--engine local` and say tasks run as plain processes |
| A task stays `queued` | Open its Placement panel: the reason is the demo ("insufficient memory on every node") |
| Dashboard blank | Reload; it polls. If the coordinator is down the page says so, which is also a point |
| Network trouble | `python scripts/dev_cluster.py --simulated-nodes 3` runs everything on the laptop |

## Rehearsal checklist

- [ ] Clean database, all nodes `online`
- [ ] A trivial task succeeds end to end
- [ ] The GPU task places on the GPU node and its explanation is readable at 1440 px
- [ ] Logs appear while the task runs
- [ ] Failover step rehearsed, or the skip decision made
- [ ] Operator token not visible on screen
