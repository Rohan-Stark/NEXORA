# Skill: agent

**Owner:** Agent Engineer. **Reviewer:** Backend Lead.

## Responsibilities

Heartbeats, runtime, execution layer, resource collection.

## Rules

1. One agent process per node, cross-platform: Windows, Linux, macOS. No OS-specific behavior outside an
   explicitly isolated platform module.
2. Outbound connections only (DM-0010). The agent exposes no control surface: its single listening
   socket is the optional read-only health endpoint bound to loopback (DM-0027).
3. Resource discovery uses `psutil` and reports measured values only: CPU, memory, disk, OS, architecture,
   Docker availability. Never report configured or invented capacity.
4. Heartbeats are sent on a fixed interval with jitter and carry a monotonic sequence; the agent
   reconnects with exponential backoff and jitter and re-registers idempotently.
5. The agent keeps no authoritative state. After restart it reconciles with the coordinator and with the
   containers actually present on the node.
6. Graceful shutdown: stop accepting work, report final status, stop or leave containers per task policy.
7. Failure to reach Docker is a reported node condition, not a crash.
8. Never log or transmit environment secrets from the host.

## Done when

Runs on all three OS (CI matrix or documented manual evidence); integration test covers register,
heartbeat, network loss and recovery against a real coordinator.
