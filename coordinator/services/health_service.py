import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.logger import get_logger
from nexora_coordinator.domain.readmodels import HealthReport

HealthCheck = Callable[[], Awaitable[None]]

_log = get_logger(__name__)


class HealthService:
    """Registry of dependency checks. PostgreSQL is required; Redis is optional (degraded mode)."""

    def __init__(self, version: str, clock: Clock, timeout_seconds: float) -> None:
        self._version = version
        self._clock = clock
        self._timeout = timeout_seconds
        self._checks: dict[str, HealthCheck] = {}

    def register(self, name: str, check: HealthCheck) -> None:
        self._checks[name] = check

    async def report(self, probe: Literal["ready", "live"]) -> HealthReport:
        now = self._clock.now()
        if probe == "live":
            return HealthReport("ok", None, self._version, now)
        results = dict(
            zip(
                self._checks,
                await asyncio.gather(
                    *(self._run(name, check) for name, check in self._checks.items())
                ),
                strict=True,
            )
        )
        if results.get("postgres") == "error":
            status = "unavailable"
        elif "error" in results.values():
            status = "degraded"
        else:
            status = "ok"
        return HealthReport(status, results, self._version, now)

    async def _run(self, name: str, check: HealthCheck) -> str:
        try:
            await asyncio.wait_for(check(), timeout=self._timeout)
        except Exception as error:
            _log.warning("health.check_failed", dependency=name, error_type=type(error).__name__)
            return "error"
        return "ok"
