import socket
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from sqlalchemy.exc import IntegrityError

from nexora_coordinator.core.clock import Clock
from nexora_coordinator.core.config import Settings
from nexora_coordinator.core.discovery import broadcast_invite
from nexora_coordinator.core.exceptions import (
    InvalidStateTransition,
    InviteExpired,
    InviteNotFound,
)
from nexora_coordinator.core.security import (
    generate_invite_code,
    generate_invite_token,
    hash_token,
)
from nexora_coordinator.database.unit_of_work import UnitOfWorkFactory
from nexora_coordinator.domain.enums import InviteStatus, OsType
from nexora_coordinator.domain.models import ConnectInvite
from nexora_coordinator.events.types import (
    InviteAccepted,
    InviteCreated,
    InviteDeclined,
    InviteRevoked,
)
from nexora_coordinator.schemas.invites import (
    DevicePresenceRequest,
    InviteCreateRequest,
    NearbyDevice,
)

PRESENCE_TTL_SECONDS = 45


def primary_local_ip() -> str:
    """Best-effort local IPv4 address reachable by peers on the LAN."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def _matches_invite(
    invite: ConnectInvite,
    *,
    ip: str | None = None,
    hostname: str | None = None,
    display_name: str | None = None,
    code: str | None = None,
) -> bool:
    if code:
        return invite.code.casefold() == code.strip().casefold()
    has_ip = invite.target_ip is not None
    has_name = bool(invite.target_name)
    # Broadcast invite: visible to every nearby device.
    if not has_ip and not has_name:
        return True
    if has_ip and ip and str(invite.target_ip) == ip:
        return True
    if has_name:
        wanted = (invite.target_name or "").strip().casefold()
        for candidate in (hostname, display_name):
            if candidate and wanted in candidate.strip().casefold():
                return True
            if candidate and candidate.strip().casefold() in wanted:
                return True
    return False


@dataclass(slots=True)
class _PresenceRecord:
    device_id: str
    hostname: str
    display_name: str
    ip_address: str
    source: str
    os_type: OsType | None
    cpu_cores: int | None
    ram_total_mib: int | None
    gpu_model: str | None
    docker_available: bool | None
    last_seen_at: datetime

    def to_schema(self) -> NearbyDevice:
        source_val: Literal["listener", "browser"] = (
            "browser" if self.source == "browser" else "listener"
        )
        return NearbyDevice(
            device_id=self.device_id,
            hostname=self.hostname,
            display_name=self.display_name,
            ip_address=self.ip_address,
            source=source_val,
            os_type=self.os_type,
            cpu_cores=self.cpu_cores,
            ram_total_mib=self.ram_total_mib,
            gpu_model=self.gpu_model,
            docker_available=self.docker_available,
            last_seen_at=self.last_seen_at,
        )


@dataclass(frozen=True, slots=True)
class RespondResult:
    invite: ConnectInvite
    registration_token: str | None


class InviteService:
    """Server-initiated device connect invites and ephemeral nearby waiting-device presence."""

    def __init__(self, uow_factory: UnitOfWorkFactory, settings: Settings, clock: Clock) -> None:
        self._uow_factory = uow_factory
        self._settings = settings
        self._clock = clock
        self._hostname = socket.gethostname()
        self._presence: dict[str, _PresenceRecord] = {}

    @property
    def server_hostname(self) -> str:
        return self._hostname

    def coordinator_url(self, host_override: str | None = None) -> str:
        host = host_override or primary_local_ip()
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self._settings.http_port}"

    async def create(
        self, request: InviteCreateRequest, scope: str, *, notify_lan: bool = True
    ) -> ConnectInvite:
        now = self._clock.now()
        expires_at = now + timedelta(minutes=request.ttl_minutes)
        invite: ConnectInvite | None = None
        for _ in range(5):
            candidate = ConnectInvite(
                id=uuid.uuid4(),
                owner_scope=scope,
                code=generate_invite_code(),
                target_name=request.target_name,
                target_ip=request.target_ip,
                message=request.message,
                status=InviteStatus.PENDING,
                token_consumed=False,
                created_at=now,
                expires_at=expires_at,
                updated_at=now,
            )
            async with self._uow_factory() as uow:
                try:
                    await uow.invites.add(candidate)
                    uow.add_event(
                        InviteCreated(
                            candidate.id,
                            candidate.code,
                            candidate.target_name,
                            str(candidate.target_ip) if candidate.target_ip else None,
                        )
                    )
                    await uow.commit()
                    invite = candidate
                    break
                except IntegrityError:
                    continue
        if invite is None:
            raise RuntimeError("Could not allocate a unique invite code")
        if notify_lan and self._settings.discovery_enabled:
            broadcast_invite(
                code=invite.code,
                http_port=self._settings.http_port,
                target_name=invite.target_name,
                target_ip=str(invite.target_ip) if invite.target_ip else None,
                message=invite.message,
                expires_at=invite.expires_at.isoformat(),
            )
        return invite

    async def list_invites(
        self, scope: str, *, status: InviteStatus | None = None, limit: int = 50
    ) -> list[ConnectInvite]:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.invites.expire_overdue(now)
            rows = await uow.invites.list_for_scope(scope=scope, status=status, limit=limit)
            await uow.commit()
            return rows

    async def revoke(self, invite_id: uuid.UUID, scope: str) -> ConnectInvite:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            invite = await uow.invites.get(invite_id, for_update=True)
            if invite is None or invite.owner_scope != scope:
                raise InviteNotFound()
            if invite.status is not InviteStatus.PENDING:
                raise InvalidStateTransition(invite.status.value)
            invite.status = InviteStatus.REVOKED
            invite.responded_at = now
            invite.updated_at = now
            uow.add_event(InviteRevoked(invite.id, invite.code))
            await uow.commit()
            return invite

    async def list_pending(
        self,
        *,
        ip: str | None = None,
        hostname: str | None = None,
        display_name: str | None = None,
        code: str | None = None,
    ) -> list[ConnectInvite]:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            await uow.invites.expire_overdue(now)
            rows = await uow.invites.list_pending(now)
            await uow.commit()
        return [
            row
            for row in rows
            if _matches_invite(
                row,
                ip=ip,
                hostname=hostname,
                display_name=display_name,
                code=code,
            )
        ]

    async def respond(
        self,
        code: str,
        *,
        action: str,
        caller_ip: str | None,
        hostname: str | None,
    ) -> RespondResult:
        now = self._clock.now()
        async with self._uow_factory() as uow:
            invite = await uow.invites.get_by_code(code.strip(), for_update=True)
            if invite is None:
                raise InviteNotFound()
            if invite.status is InviteStatus.PENDING and invite.expires_at <= now:
                invite.status = InviteStatus.EXPIRED
                invite.updated_at = now
                await uow.commit()
                raise InviteExpired()
            if invite.status is not InviteStatus.PENDING:
                raise InvalidStateTransition(invite.status.value)
            invite.responded_at = now
            invite.updated_at = now
            invite.accepted_by_ip = caller_ip
            invite.accepted_by_hostname = hostname
            token: str | None = None
            if action == "accept":
                token = generate_invite_token()
                invite.status = InviteStatus.ACCEPTED
                invite.claim_token_hash = hash_token(token)
                uow.add_event(InviteAccepted(invite.id, invite.code, hostname))
            else:
                invite.status = InviteStatus.DECLINED
                uow.add_event(InviteDeclined(invite.id, invite.code))
            await uow.commit()
            return RespondResult(invite=invite, registration_token=token)

    async def verify_claim_token(self, token: str) -> ConnectInvite | None:
        """Check whether a one-time `dmi_` ticket is valid for registering a node."""
        now = self._clock.now()
        claim_hash = hash_token(token)
        async with self._uow_factory() as uow:
            invite = await uow.invites.get_by_claim_hash(claim_hash)
            if invite is None:
                return None
            if (
                invite.status is not InviteStatus.ACCEPTED
                or invite.token_consumed
                or invite.expires_at <= now
            ):
                return None
            return invite

    async def consume_claim_token(self, invite_id: uuid.UUID, node_id: uuid.UUID) -> bool:
        """Atomically mark an invite ticket used and attach the newly registered node ID."""
        now = self._clock.now()
        async with self._uow_factory() as uow:
            consumed = await uow.invites.consume_claim(invite_id, node_id, now)
            await uow.commit()
            return consumed

    def record_presence(
        self, request: DevicePresenceRequest, caller_ip: str
    ) -> NearbyDevice:
        now = self._clock.now()
        self._prune_presence(now)
        record = _PresenceRecord(
            device_id=request.device_id,
            hostname=request.hostname,
            display_name=request.display_name or request.hostname,
            ip_address=caller_ip,
            source=request.source,
            os_type=request.os_type,
            cpu_cores=request.cpu_cores,
            ram_total_mib=request.ram_total_mib,
            gpu_model=request.gpu_model,
            docker_available=request.docker_available,
            last_seen_at=now,
        )
        self._presence[request.device_id] = record
        return record.to_schema()

    def list_devices(self) -> list[NearbyDevice]:
        now = self._clock.now()
        self._prune_presence(now)
        records = sorted(
            self._presence.values(),
            key=lambda item: item.last_seen_at,
            reverse=True,
        )
        return [item.to_schema() for item in records]

    def _prune_presence(self, now: datetime) -> None:
        cutoff = now - timedelta(seconds=PRESENCE_TTL_SECONDS)
        stale = [key for key, item in self._presence.items() if item.last_seen_at < cutoff]
        for key in stale:
            self._presence.pop(key, None)
