# agent

Node runtime: measures resources, registers, heartbeats, runs tasks as local processes, streams logs and
reports results. Design: `docs/architecture/agent-runtime.md`; decisions DM-0025 to DM-0032.

- **Owner:** Agent Engineer. **Skill:** `.claude/skills/agent_skill.md`, `execution_skill.md`.
- **Stack:** Python 3.12+, httpx, Pydantic v2, structlog, psutil, Docker SDK (availability probe only).
- **Layout:** this directory is the Python package `nexora_agent` (as `coordinator/` is
  `nexora_coordinator`, DM-0023). Never run files from inside it as scripts: a package named `logging`
  would shadow the standard library. Use `python -m nexora_agent`.
- **Constraints:** outbound connections only plus one loopback health endpoint (DM-0027); Windows, Linux,
  macOS; local process execution only in this phase (Docker execution is a later phase).

## Run

```bash
pip install ./agent
export NEXORA_AGENT_COORDINATOR_URL=http://coordinator.example:8000
export NEXORA_AGENT_JOIN_TOKEN=dmj_...        # the coordinator's join token
python -m nexora_agent                        # or: nexora-agent
```

Stop with Ctrl+C or SIGTERM; the agent finishes or abandons running tasks within
`SHUTDOWN_GRACE_SECONDS`, flushes logs and reports, then exits. Health: `curl http://127.0.0.1:8477/health`.
Settings are listed in the architecture document. Exit codes: 0 normal, 1 failure, 2 invalid configuration,
3 another agent already uses the state directory.

## Test

```bash
python -m pytest tests/unit -k agent --cov=nexora_agent --cov-branch      # offline
python -m pytest -m "integration or e2e" tests/integration/test_agent_integration.py tests/e2e
```

The second command needs PostgreSQL and Redis (`NEXORA_TEST_DATABASE_URL`, `NEXORA_TEST_REDIS_URL`).
