import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from nexora_coordinator.domain.enums import InviteStatus
from nexora_coordinator.domain.models import ConnectInvite


class InviteRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, invite: ConnectInvite) -> None:
        self._session.add(invite)
        await self._session.flush()

    async def get(self, invite_id: uuid.UUID, *, for_update: bool = False) -> ConnectInvite | None:
        statement = (
            sa.select(ConnectInvite)
            .where(ConnectInvite.id == invite_id)
            .execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get_by_code(self, code: str, *, for_update: bool = False) -> ConnectInvite | None:
        statement = (
            sa.select(ConnectInvite)
            .where(sa.func.upper(ConnectInvite.code) == code.upper())
            .execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get_by_claim_hash(
        self, claim_hash: str, *, for_update: bool = False
    ) -> ConnectInvite | None:
        statement = (
            sa.select(ConnectInvite)
            .where(ConnectInvite.claim_token_hash == claim_hash)
            .execution_options(populate_existing=True)
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def expire_overdue(self, now: datetime) -> int:
        statement = (
            sa.update(ConnectInvite)
            .where(ConnectInvite.status == InviteStatus.PENDING, ConnectInvite.expires_at <= now)
            .values(status=InviteStatus.EXPIRED, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(statement)
        return int(result.rowcount or 0)  # type: ignore[attr-defined]

    async def list_for_scope(
        self, *, scope: str, status: InviteStatus | None = None, limit: int = 50
    ) -> list[ConnectInvite]:
        statement = sa.select(ConnectInvite).where(ConnectInvite.owner_scope == scope)
        if status is not None:
            statement = statement.where(ConnectInvite.status == status)
        statement = statement.order_by(ConnectInvite.created_at.desc(), ConnectInvite.id.desc()).limit(
            limit
        )
        return list((await self._session.execute(statement)).scalars())

    async def list_pending(self, now: datetime, *, limit: int = 50) -> list[ConnectInvite]:
        statement = (
            sa.select(ConnectInvite)
            .where(ConnectInvite.status == InviteStatus.PENDING, ConnectInvite.expires_at > now)
            .order_by(ConnectInvite.created_at.desc())
            .limit(limit)
        )
        return list((await self._session.execute(statement)).scalars())

    async def update_fields(self, invite_id: uuid.UUID, values: dict[str, Any]) -> None:
        await self._session.execute(
            sa.update(ConnectInvite)
            .where(ConnectInvite.id == invite_id)
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def consume_claim(
        self, invite_id: uuid.UUID, node_id: uuid.UUID, now: datetime
    ) -> bool:
        statement = (
            sa.update(ConnectInvite)
            .where(
                ConnectInvite.id == invite_id,
                ConnectInvite.status == InviteStatus.ACCEPTED,
                ConnectInvite.token_consumed.is_(False),
                ConnectInvite.expires_at > now,
            )
            .values(token_consumed=True, accepted_node_id=node_id, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        result = await self._session.execute(statement)
        return bool(result.rowcount)  # type: ignore[attr-defined]
