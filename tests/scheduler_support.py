"""Builders for scheduler unit tests: plain values in, no services."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import NAMESPACE_DNS, UUID, uuid5

from nexora_coordinator.domain.capacity import NodeFacts, Reserved
from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.services.scheduler.models import (
    NodeLoadSnapshot,
    NodeSnapshot,
    PlacementRequest,
    SchedulingPolicy,
    TaskRequirement,
)

EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
POLICY = SchedulingPolicy()


def node_uuid(name: str) -> UUID:
    return uuid5(NAMESPACE_DNS, f"{name}.scheduler.test")


def snapshot(
    name: str = "node-a",
    *,
    cpu_cores: int = 8,
    ram_mib: int = 16_384,
    os_type: OsType = OsType.LINUX,
    gpu: str | None = None,
    status: NodeStatus = NodeStatus.ONLINE,
    docker: bool = True,
    cpu_usage: float | None = 10.0,
    ram_usage: float | None = 30.0,
    gpu_usage: float | None = None,
    reserved_cpu: float = 0,
    reserved_mem: int = 0,
    gpu_reserved: bool = False,
    active: int = 0,
    queue_depth: int = 0,
    age: float | None = 1.0,
    failures: int = 0,
    tags: frozenset[str] = frozenset(),
    registered_offset: int = 0,
) -> NodeSnapshot:
    return NodeSnapshot(
        node_id=node_uuid(name),
        hostname=name,
        facts=NodeFacts(status, docker, os_type, cpu_cores, ram_mib, gpu is not None, gpu),
        reserved=Reserved(Decimal(str(reserved_cpu)), reserved_mem, gpu_reserved, active),
        load=NodeLoadSnapshot(
            cpu_usage_percent=cpu_usage,
            ram_usage_percent=ram_usage,
            gpu_usage_percent=gpu_usage,
            running_tasks=active,
            queue_depth=queue_depth,
            health_state=status,
            last_heartbeat_at=None if age is None else EPOCH - timedelta(seconds=age),
            heartbeat_age_seconds=age,
        ),
        registered_at=EPOCH + timedelta(seconds=registered_offset),
        tags=tags,
        recent_failures=failures,
    )


def requirement(**overrides: Any) -> TaskRequirement:
    values: dict[str, Any] = {"cpu_cores": Decimal(1), "memory_mib": 512}
    values.update(overrides)
    if not isinstance(values["cpu_cores"], Decimal):
        values["cpu_cores"] = Decimal(str(values["cpu_cores"]))
    return TaskRequirement(**values)


def request(
    excluded: frozenset[UUID] = frozenset(), name: str | None = "build", **overrides: Any
) -> PlacementRequest:
    return PlacementRequest(node_uuid("task"), name, requirement(**overrides), excluded)
