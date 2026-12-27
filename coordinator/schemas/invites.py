import ipaddress
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator

from nexora_coordinator.domain.enums import InviteStatus, OsType
from nexora_coordinator.domain.models import ConnectInvite
from nexora_coordinator.schemas.common import RequestModel, ResponseModel, UtcDatetime


class InviteCreateRequest(RequestModel):
    target_name: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    target_ip: str | None = None
    message: Annotated[str, StringConstraints(max_length=280)] | None = None
    ttl_minutes: Annotated[int, Field(ge=1, le=1440)] = 15

    @field_validator("target_ip")
    @classmethod
    def _validate_ip(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return str(ipaddress.ip_address(value.strip()))

    @field_validator("target_name", "message")
    @classmethod
    def _strip_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class InviteView(ResponseModel):
    id: UUID
    code: str
    target_name: str | None
    target_ip: str | None
    message: str | None
    status: InviteStatus
    accepted_node_id: UUID | None
    accepted_by_ip: str | None
    accepted_by_hostname: str | None
    token_consumed: bool
    created_at: UtcDatetime
    expires_at: UtcDatetime
    responded_at: UtcDatetime | None
    server_hostname: str
    coordinator_url: str

    @classmethod
    def from_model(
        cls,
        invite: ConnectInvite,
        *,
        server_hostname: str,
        coordinator_url: str,
    ) -> Self:
        return cls(
            id=invite.id,
            code=invite.code,
            target_name=invite.target_name,
            target_ip=str(invite.target_ip) if invite.target_ip is not None else None,
            message=invite.message,
            status=invite.status,
            accepted_node_id=invite.accepted_node_id,
            accepted_by_ip=str(invite.accepted_by_ip) if invite.accepted_by_ip is not None else None,
            accepted_by_hostname=invite.accepted_by_hostname,
            token_consumed=invite.token_consumed,
            created_at=invite.created_at,
            expires_at=invite.expires_at,
            responded_at=invite.responded_at,
            server_hostname=server_hostname,
            coordinator_url=coordinator_url,
        )


class InviteListResponse(ResponseModel):
    items: list[InviteView]


class InviteRespondRequest(RequestModel):
    action: Literal["accept", "decline"]
    hostname: Annotated[str, StringConstraints(min_length=1, max_length=253)] | None = None


class InviteRespondResponse(ResponseModel):
    invite: InviteView
    registration_token: str | None = None
    coordinator_url: str


class DevicePresenceRequest(RequestModel):
    device_id: Annotated[str, StringConstraints(min_length=4, max_length=128)]
    hostname: Annotated[str, StringConstraints(min_length=1, max_length=253)]
    display_name: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    source: Literal["listener", "browser"] = "listener"
    os_type: OsType | None = None
    cpu_cores: Annotated[int, Field(ge=1, le=4096)] | None = None
    ram_total_mib: Annotated[int, Field(ge=64)] | None = None
    gpu_model: Annotated[str, StringConstraints(max_length=128)] | None = None
    docker_available: bool | None = None


class NearbyDevice(ResponseModel):
    device_id: str
    hostname: str
    display_name: str
    ip_address: str
    source: Literal["listener", "browser"]
    os_type: OsType | None
    cpu_cores: int | None
    ram_total_mib: int | None
    gpu_model: str | None
    docker_available: bool | None
    last_seen_at: UtcDatetime


class NearbyDeviceListResponse(ResponseModel):
    items: list[NearbyDevice]


class DevicePresenceResponse(ResponseModel):
    device: NearbyDevice
    invites: list[InviteView]
    server_hostname: str
    coordinator_url: str
