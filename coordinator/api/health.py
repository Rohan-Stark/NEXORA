from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from nexora_coordinator.dependencies.auth import ContainerDep
from nexora_coordinator.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    summary="Health of the coordinator",
    description="`ready` (default) checks PostgreSQL and Redis; `live` only confirms the process responds. "
    "PostgreSQL failure returns 503, Redis failure reports `degraded` with 200.",
    response_model=HealthResponse,
    response_model_exclude_none=True,
    responses={503: {"model": HealthResponse, "description": "PostgreSQL unavailable"}},
)
async def health(
    response: Response,
    container: ContainerDep,
    probe: Annotated[Literal["ready", "live"], Query()] = "ready",
) -> HealthResponse:
    report = await container.health.report(probe)
    if report.status == "unavailable":
        response.status_code = 503
    return HealthResponse.from_report(report)
