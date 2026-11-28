# Agent runtime summary (Phase 3)

Condensed for fast loading. Authority: `/DECISIONS.md` DM-0025 to DM-0032, then
`docs/architecture/agent-runtime.md` and the generated `docs/architecture/agent-state-machine.md`.

## Agent design decisions

- `agent/` is the Python package `nexora_agent` (DM-0025); run `python -m nexora_agent`, never a file
  inside it (its `logging/` package would shadow the standard library).
- One asyncio loop; `httpx`; blocking probes in threads; constructor injection wired in `app/container.py`.
- The agent reads the wire contract from its own models and never imports coordinator code. The coordinator
  has no task-poll endpoint, so the heartbeat response is the poll (DM-0026).
- Runtime state machine: `initializing`, `registering`, `online`, `idle`, `busy`, `offline`, `error`;
  only the transitions in `state/node_state.py` are legal and the documentation is generated from them.
- The only listening socket is a read-only loopback health endpoint (DM-0027); tags stay local (the
  contract has no tag field).
- Local state is one atomic JSON file plus an instance lock; the node token is never persisted (DM-0028).

## Failure recovery decisions (DM-0029)

- Registration retries forever with backoff; a rejected join token is fatal (exit 1).
- A heartbeat cycle retries briefly; three failed cycles make the node `offline`; the first success returns
  it to `online`. `401` or `403` re-registers (new node token) and keeps all queued data.
- `started` and `result` go through a FIFO outbox, persisted after the first failed delivery, restored at
  start. Logs use a per-task ordered retry queue, persisted the same way; resending is idempotent.
- Refusals are dropped and counted; `413` splits the batch first; the pending log cap drops oldest first.
- Shutdown kills unfinished tasks without reporting them; the coordinator's loss rules decide (DM-0016).
  Processes left by a crashed agent are killed at the next start (pid plus creation time).
- Tasks whose result is not yet acknowledged stay in `active_tasks` so they are not declared lost.

## Collector strategy (DM-0031)

Collectors return frozen DTOs with a status and never raise for expected conditions; the snapshot carries
warnings. Only an unsupported OS or architecture stops the agent. GPU is present only when `nvidia-smi`
lists a device (DM-0019). The machine id is a `uuid5` of the OS identifier. All OS-specific code is in
`app/osdep.py`. Docker availability is reported, never required.

## Execution strategy (DM-0030)

`ExecutionEngine` interface; `LocalExecutionEngine` runs processes. One string is a shell line; a list is an
argument vector; `python`/`python3`/`py` use the agent interpreter; script extensions pick their
interpreter. `image` is ignored; resources are not enforced. Scrubbed environment, per-task working
directory, whole-tree kill on timeout or stop, int32 exit codes, structured `ExecutionResult`.

## Verification state

- Offline: 350 agent unit tests, 95 % branch coverage, strict mypy, ruff, strict mkdocs (Windows only).
- Not run: `tests/integration/test_agent_integration.py` and `tests/e2e/` (need PostgreSQL and Redis; the
  user has not provisioned them), the macOS and Linux CI legs, the hosted workflow.
