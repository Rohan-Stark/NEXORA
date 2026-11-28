from typing import Annotated

from fastapi import APIRouter, Query

from nexora_coordinator.api.responses import error_responses
from nexora_coordinator.dependencies.auth import ContainerDep, OperatorPrincipal
from nexora_coordinator.schemas.cluster import ClusterSummary

router = APIRouter(prefix="/cluster", tags=["cluster"])


@router.get(
    "/summary",
    summary="Cluster summary",
    description="Node and task counts, capacity (total, online, reserved, available), liveness findings, "
    "activity per time bucket and the most recent registrations, executions, failures and placements. "
    "Capacity is on a reservation basis, as the scheduler sees it.",
    response_model=ClusterSummary,
    responses=error_responses(401, 422, 503),
)
async def cluster_summary(
    principal: OperatorPrincipal,
    container: ContainerDep,
    window_hours: Annotated[int, Query(ge=1, le=168)] = 24,
    bucket_minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
    recent: Annotated[int, Query(ge=1, le=25)] = 8,
) -> ClusterSummary:
    data = await container.cluster_summary.summary(
        principal.scope, window_hours=window_hours, bucket_minutes=bucket_minutes, recent=recent
    )
    return ClusterSummary.from_data(data)
