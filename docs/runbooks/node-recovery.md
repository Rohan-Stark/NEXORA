# Runbook: node recovery

A node is shown **offline**, a task is stuck on a node, or a machine has stopped appearing.

## Symptoms

- Nodes page shows the node `offline` (no heartbeat for 45 s by default); the overview counts it under "offline or stale".
- Tasks that were `assigned` to it return to `queued` at once; `running` ones return after the grace period (120 s by
  default) with a `failover_triggered` event.
- The Scheduler page shows `node_offline` or `heartbeat_stale` rejections for it.

## What the platform does by itself

Nothing needs doing for a crash or a reboot. The agent restarts, registers again (same identity, new token), becomes
`idle`, and the node is `online` within one heartbeat. Work that was moved stays moved; the node is excluded for the
failed task for five minutes (`NEXORA_FAILOVER_EXCLUSION_SECONDS`). This was tested by killing an agent mid-task and by
restarting one with its state directory (`tests/e2e/failover_flow`, `node_registration`, `heartbeat_flow`).

## Diagnose

1. **Is the agent running?** `curl http://127.0.0.1:8477/health` on the node (the health endpoint listens on loopback only).
   It returns the agent state (`idle`, `busy`, `offline`, ...) and its retry and failure counters.
2. **Read the agent log** (JSON on stdout). Look for:

   | Event | Meaning | Action |
   |-------|---------|--------|
   | `api.unreachable`, `api.timeout`, `heartbeat.retry` | Cannot reach the coordinator | Check the URL, the VPN (`tailscale status`), the firewall; see the [coordinator runbook](coordinator-recovery.md) |
   | `registration.rejected` | The join token is wrong or the coordinator refused the node | Re-check `NEXORA_AGENT_JOIN_TOKEN` against the coordinator's `NEXORA_AUTH_JOIN_TOKEN` |
   | `agent.already_running` | Another agent instance holds the state-directory lock | Stop the other instance; never share a state directory |
   | `local_store.corrupt` | The state file was unreadable; it was moved aside and a new identity file is created | Expect a new node record if the machine id cannot be read; the old one stays offline |
   | `discovery.degraded` | A probe (GPU, Docker) failed | The node still works for tasks that do not need it; fix the dependency |
   | `execution.docker_unavailable` | Docker is not reachable | See the [Docker runbook](docker-recovery.md) |
3. **Is the clock right?** Large clock skew breaks nothing structurally but makes timestamps in the console confusing.

## Recover

| Situation | Steps |
|-----------|-------|
| Agent crashed or machine rebooted | Start the agent (`python -m nexora_agent`, or restart its service). It rejoins by itself |
| Agent cannot reach the coordinator | Fix connectivity; the agent keeps retrying with backoff and queues results and logs durably, then delivers them in order |
| Node is gone for good | Nothing to do; its tasks already moved. The offline record stays for history; remove the machine from the fleet by shutting its agent down |
| A task seems stuck `running` on a dead node | Wait for the grace period; to move such tasks sooner, lower `NEXORA_FAILOVER_RUNNING_GRACE_SECONDS` (and `NEXORA_FAILOVER_HEARTBEAT_TIMEOUT_SECONDS`) and restart the coordinator. There is no manual reschedule endpoint in v1 |
| Same task ran twice after a partition | Expected at-least-once behaviour: the coordinator rejects the old attempt's report (`STALE_ATTEMPT`). Make tasks idempotent |
| Two machines appear as one node | They share a machine id (a cloned image). Give the clone a unique id, or reinstall the agent there |

## Verify

The node is `online`, its `last_seen` is moving, **Health** shows no findings, and a small task placed on it completes.

## Prevent

Run the agent under a supervisor that restarts it, keep the state directory on durable storage, and keep heartbeat
latency well below the 45 s offline threshold (see the [cluster benchmark](../testing/benchmark-reports.md)).
