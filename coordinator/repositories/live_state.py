import json
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import cast

from redis.asyncio import Redis

from nexora_coordinator.domain.readmodels import MetricsData


@dataclass(frozen=True, slots=True)
class LiveState:
    received_at: datetime
    session_id: str
    sequence: int
    cpu_usage_percent: float
    ram_usage_percent: float
    gpu_usage_percent: float | None
    disk_usage_percent: float
    docker_available: bool
    persisted_at: datetime | None
    misses: dict[str, int] = field(default_factory=dict)

    def metrics(self) -> MetricsData:
        return MetricsData(
            cpu_usage_percent=self.cpu_usage_percent,
            ram_usage_percent=self.ram_usage_percent,
            gpu_usage_percent=self.gpu_usage_percent,
            disk_usage_percent=self.disk_usage_percent,
            recorded_at=self.received_at,
        )


def _to_millis(moment: datetime) -> str:
    return str(int(moment.timestamp() * 1000))


def _from_millis(value: str) -> datetime:
    return datetime.fromtimestamp(int(value) / 1000, UTC)


_PUBLISH = """
local previous = redis.call('HMGET', KEYS[1], 'session_id', 'sequence', 'receipt_order')
if previous[1] == ARGV[1] and previous[2] then
    if #previous[2] > #ARGV[2] or (#previous[2] == #ARGV[2] and previous[2] >= ARGV[2]) then return 0 end
elseif previous[3] and previous[3] > ARGV[3] then return 0 end
for i = 5, #ARGV, 2 do redis.call('HSET', KEYS[1], ARGV[i], ARGV[i + 1]) end
redis.call('EXPIRE', KEYS[1], ARGV[4])
return 1
"""


class LiveStateRepository:
    """Redis hash per node holding the latest heartbeat; keys expire after the offline window (DM-0017)."""

    def __init__(self, client: Redis, key_prefix: str, ttl_seconds: int) -> None:
        self._client = client
        self._prefix = key_prefix
        self._ttl = ttl_seconds

    def key(self, node_id: uuid.UUID) -> str:
        return f"{self._prefix}node:{node_id}:live"

    async def put(self, node_id: uuid.UUID, state: LiveState) -> None:
        mapping = {
            "receipt_order": state.received_at.astimezone(UTC).isoformat(timespec="microseconds"),
            "misses": json.dumps(state.misses),
            "received_at": _to_millis(state.received_at),
            "session_id": state.session_id,
            "sequence": str(state.sequence),
            "cpu_usage_percent": str(state.cpu_usage_percent),
            "ram_usage_percent": str(state.ram_usage_percent),
            "gpu_usage_percent": ""
            if state.gpu_usage_percent is None
            else str(state.gpu_usage_percent),
            "disk_usage_percent": str(state.disk_usage_percent),
            "docker_available": "1" if state.docker_available else "0",
            "persisted_at": "" if state.persisted_at is None else _to_millis(state.persisted_at),
        }
        fields = [part for pair in mapping.items() for part in pair]
        await self._client.eval(
            _PUBLISH,
            1,
            self.key(node_id),
            state.session_id,
            str(state.sequence),
            mapping["receipt_order"],
            str(self._ttl),
            *fields,
        )

    async def get(self, node_id: uuid.UUID) -> LiveState | None:
        raw = await self._client.hgetall(self.key(node_id))
        return self._parse(cast("dict[str, str]", raw))

    async def get_many(self, node_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, LiveState]:
        ids = list(node_ids)
        if not ids:
            return {}
        async with self._client.pipeline(transaction=False) as pipe:
            for node_id in ids:
                pipe.hgetall(self.key(node_id))
            results = await pipe.execute()
        found: dict[uuid.UUID, LiveState] = {}
        for node_id, raw in zip(ids, results, strict=True):
            state = self._parse(raw)
            if state is not None:
                found[node_id] = state
        return found

    async def exists(self, node_id: uuid.UUID) -> bool:
        return bool(await self._client.exists(self.key(node_id)))

    async def ping(self) -> None:
        await self._client.ping()

    @staticmethod
    def _parse(raw: dict[str, str]) -> LiveState | None:
        if not raw:
            return None
        return LiveState(
            received_at=_from_millis(raw["received_at"]),
            session_id=raw["session_id"],
            sequence=int(raw["sequence"]),
            cpu_usage_percent=float(raw["cpu_usage_percent"]),
            ram_usage_percent=float(raw["ram_usage_percent"]),
            gpu_usage_percent=float(raw["gpu_usage_percent"]) if raw["gpu_usage_percent"] else None,
            disk_usage_percent=float(raw["disk_usage_percent"]),
            docker_available=raw["docker_available"] == "1",
            persisted_at=_from_millis(raw["persisted_at"]) if raw["persisted_at"] else None,
            misses=json.loads(raw.get("misses", "{}")),
        )
