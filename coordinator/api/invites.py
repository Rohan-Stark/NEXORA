from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request

from nexora_coordinator.api.responses import error_responses
from nexora_coordinator.dependencies.auth import ContainerDep, OperatorPrincipal
from nexora_coordinator.dependencies.container import Container
from nexora_coordinator.domain.enums import InviteStatus
from nexora_coordinator.schemas.invites import (
    DevicePresenceRequest,
    DevicePresenceResponse,
    InviteCreateRequest,
    InviteListResponse,
    InviteRespondRequest,
    InviteRespondResponse,
    InviteView,
    NearbyDeviceListResponse,
)

router = APIRouter(prefix="/invites", tags=["invites"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client and request.client.host else "127.0.0.1"


def _request_coordinator_url(request: Request, container: Container) -> str:
    host = request.url.hostname
    if not host or host in ("0.0.0.0", "127.0.0.1", "::1", "localhost"):  # noqa: S104
        return container.invites.coordinator_url()
    return container.invites.coordinator_url(host)


@router.post(
    "",
    summary="Send a connect invite",
    description="Creates a pending connect invite and broadcasts a LAN notification so nearby "
    "devices listening for invites see the request immediately.",
    response_model=InviteView,
    status_code=201,
    responses=error_responses(400, 401, 422, 503),
)
async def create_invite(
    body: InviteCreateRequest,
    request: Request,
    principal: OperatorPrincipal,
    container: ContainerDep,
) -> InviteView:
    invite = await container.invites.create(body, principal.scope)
    return InviteView.from_model(
        invite,
        server_hostname=container.invites.server_hostname,
        coordinator_url=_request_coordinator_url(request, container),
    )


@router.get(
    "",
    summary="List connect invites",
    response_model=InviteListResponse,
    responses=error_responses(401, 422, 503),
)
async def list_invites(
    request: Request,
    principal: OperatorPrincipal,
    container: ContainerDep,
    status_filter: Annotated[InviteStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> InviteListResponse:
    rows = await container.invites.list_invites(
        principal.scope, status=status_filter, limit=limit
    )
    coord_url = _request_coordinator_url(request, container)
    return InviteListResponse(
        items=[
            InviteView.from_model(
                row,
                server_hostname=container.invites.server_hostname,
                coordinator_url=coord_url,
            )
            for row in rows
        ]
    )


@router.delete(
    "/{id}",
    summary="Revoke a pending connect invite",
    response_model=InviteView,
    responses=error_responses(401, 404, 409, 503),
)
async def revoke_invite(
    id: UUID,
    request: Request,
    principal: OperatorPrincipal,
    container: ContainerDep,
) -> InviteView:
    invite = await container.invites.revoke(id, principal.scope)
    return InviteView.from_model(
        invite,
        server_hostname=container.invites.server_hostname,
        coordinator_url=_request_coordinator_url(request, container),
    )


@router.get(
    "/devices",
    summary="List waiting nearby devices",
    description="Devices running the invite listener or viewing the /join portal appear here while waiting.",
    response_model=NearbyDeviceListResponse,
    responses=error_responses(401, 503),
)
async def list_devices(
    principal: OperatorPrincipal, container: ContainerDep
) -> NearbyDeviceListResponse:
    return NearbyDeviceListResponse(items=container.invites.list_devices())


@router.post(
    "/presence",
    summary="Announce a waiting device and check for invites",
    description="Public endpoint for trusted private networks. Friend laptops announce they are "
    "ready to receive invites and immediately get back any matching pending invite requests.",
    response_model=DevicePresenceResponse,
    responses=error_responses(400, 422, 503),
)
async def announce_presence(
    body: DevicePresenceRequest, request: Request, container: ContainerDep
) -> DevicePresenceResponse:
    caller_ip = _client_ip(request)
    device = container.invites.record_presence(body, caller_ip)
    pending = await container.invites.list_pending(
        ip=caller_ip,
        hostname=body.hostname,
        display_name=body.display_name,
    )
    coord_url = _request_coordinator_url(request, container)
    return DevicePresenceResponse(
        device=device,
        invites=[
            InviteView.from_model(
                row,
                server_hostname=container.invites.server_hostname,
                coordinator_url=coord_url,
            )
            for row in pending
        ],
        server_hostname=container.invites.server_hostname,
        coordinator_url=coord_url,
    )


@router.get(
    "/pending",
    summary="Poll pending connect invites",
    description="Public endpoint for trusted private networks so a friend's laptop or /join page "
    "can see active invite requests sent by the server.",
    response_model=InviteListResponse,
    responses=error_responses(422, 503),
)
async def list_pending_invites(
    request: Request,
    container: ContainerDep,
    hostname: Annotated[str | None, Query(max_length=253)] = None,
    name: Annotated[str | None, Query(max_length=128)] = None,
    code: Annotated[str | None, Query(max_length=32)] = None,
) -> InviteListResponse:
    caller_ip = _client_ip(request)
    rows = await container.invites.list_pending(
        ip=caller_ip,
        hostname=hostname,
        display_name=name,
        code=code,
    )
    coord_url = _request_coordinator_url(request, container)
    return InviteListResponse(
        items=[
            InviteView.from_model(
                row,
                server_hostname=container.invites.server_hostname,
                coordinator_url=coord_url,
            )
            for row in rows
        ]
    )


@router.post(
    "/{code}/respond",
    summary="Accept or decline a connect invite",
    description="Accepting issues a single-use `dmi_` registration ticket so the device can join "
    "without ever receiving the cluster's master join token.",
    response_model=InviteRespondResponse,
    responses=error_responses(400, 404, 409, 422, 503),
)
async def respond_to_invite(
    code: str,
    body: InviteRespondRequest,
    request: Request,
    container: ContainerDep,
) -> InviteRespondResponse:
    result = await container.invites.respond(
        code,
        action=body.action,
        caller_ip=_client_ip(request),
        hostname=body.hostname,
    )
    coord_url = _request_coordinator_url(request, container)
    return InviteRespondResponse(
        invite=InviteView.from_model(
            result.invite,
            server_hostname=container.invites.server_hostname,
            coordinator_url=coord_url,
        ),
        registration_token=result.registration_token,
        coordinator_url=coord_url,
    )
