from enum import StrEnum
from typing import Literal, Self

from nexora_coordinator.domain.readmodels import HealthReport
from nexora_coordinator.schemas.common import ResponseModel, UtcDatetime


class HealthStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class HealthChecks(ResponseModel):
    postgres: Literal["ok", "error"]
    redis: Literal["ok", "error"]


class HealthResponse(ResponseModel):
    status: HealthStatus
    version: str
    time: UtcDatetime
    checks: HealthChecks | None = None

    @classmethod
    def from_report(cls, report: HealthReport) -> Self:
        return cls.model_validate(
            {
                "status": report.status,
                "version": report.version,
                "time": report.time,
                "checks": report.checks,
            }
        )
