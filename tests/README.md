# tests

Unit, integration and end-to-end tests. Policy and layout: `docs/testing/strategy.md`.

- **Owner:** QA Lead. **Skill:** `.claude/skills/testing_skill.md`.
- Coordinator: `unit/` runs by default; `integration/` requires explicit selection and dedicated
  PostgreSQL and Redis URLs. See [coordinator operations](../docs/api/coordinator.md).
- Agent (files `test_agent_*.py`, support in `agent_support.py` and `live_coordinator.py`): the unit tests
  need no services (real processes and sockets; a scripted loopback endpoint injects transport failures,
  DM-0032). `integration/test_agent_integration.py` and `e2e/` run the agent against the real coordinator
  over HTTP and need the same PostgreSQL and Redis URLs:
  `python -m pytest -m "integration or e2e" tests/integration/test_agent_integration.py tests/e2e`.
- Integration and end-to-end tests use real PostgreSQL, Redis and Docker (DM-0007). No mocked
  infrastructure.
- Pytest configuration lives in the root `pyproject.toml`.
