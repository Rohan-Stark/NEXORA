from decimal import Decimal

import pytest

from nexora_coordinator.domain.capacity import (
    NodeFacts,
    Requirements,
    Reserved,
    allocatable_cpu,
    allocatable_memory_mib,
    placement_violations,
)
from nexora_coordinator.domain.enums import NodeStatus, OsType

pytestmark = pytest.mark.unit

FRACTION = 0.9
IDLE = Reserved(Decimal(0), 0, False, 0)


def node(**overrides: object) -> NodeFacts:
    values: dict[str, object] = {
        "status": NodeStatus.ONLINE,
        "docker_available": True,
        "os_type": OsType.LINUX,
        "cpu_cores": 8,
        "ram_total_mib": 16384,
        "gpu_present": False,
        "gpu_model": None,
    }
    values.update(overrides)
    return NodeFacts(**values)  # type: ignore[arg-type]


def request(**overrides: object) -> Requirements:
    values: dict[str, object] = {
        "cpu_cores": Decimal("1"),
        "memory_mib": 512,
        "gpu": False,
        "gpu_model": None,
        "os_type": None,
    }
    values.update(overrides)
    return Requirements(**values)  # type: ignore[arg-type]


def test_matching_node_has_no_violations() -> None:
    assert placement_violations(node(), IDLE, request(), FRACTION) == []


@pytest.mark.parametrize(
    ("facts", "reserved", "wanted", "code"),
    [
        (node(status=NodeStatus.OFFLINE), IDLE, request(), "node_offline"),
        (node(docker_available=False), IDLE, request(), "docker_unavailable"),
        (node(), IDLE, request(os_type=OsType.WINDOWS), "os_mismatch"),
        (node(), IDLE, request(gpu=True), "gpu_required"),
        (
            node(gpu_present=True, gpu_model="RTX 4090"),
            Reserved(Decimal(1), 512, True, 1),
            request(gpu=True),
            "gpu_busy",
        ),
        (
            node(gpu_present=True, gpu_model="RTX 4090"),
            IDLE,
            request(gpu=True, gpu_model="RTX 3060"),
            "gpu_model_mismatch",
        ),
        (
            node(),
            Reserved(Decimal("6.5"), 0, False, 1),
            request(cpu_cores=Decimal("0.8")),
            "insufficient_cpu",
        ),
        (
            node(),
            Reserved(Decimal(0), 13000, False, 1),
            request(memory_mib=1800),
            "insufficient_memory",
        ),
    ],
)
def test_each_hard_constraint_reports_its_code(
    facts: NodeFacts, reserved: Reserved, wanted: Requirements, code: str
) -> None:
    assert code in placement_violations(facts, reserved, wanted, FRACTION)


def test_all_violations_are_reported_together() -> None:
    codes = placement_violations(
        node(status=NodeStatus.OFFLINE, docker_available=False),
        IDLE,
        request(os_type=OsType.MACOS),
        FRACTION,
    )
    assert codes == ["node_offline", "docker_unavailable", "os_mismatch"]


def test_gpu_model_match_is_case_insensitive() -> None:
    facts = node(gpu_present=True, gpu_model="RTX 3060")
    assert (
        placement_violations(facts, IDLE, request(gpu=True, gpu_model="rtx 3060"), FRACTION) == []
    )


def test_free_cpu_boundary_uses_allocatable_fraction() -> None:
    facts = node()
    assert allocatable_cpu(facts, FRACTION) == Decimal("7.2")
    reserved = Reserved(Decimal("6.5"), 0, False, 1)
    assert placement_violations(facts, reserved, request(cpu_cores=Decimal("0.7")), FRACTION) == []
    assert placement_violations(facts, reserved, request(cpu_cores=Decimal("0.71")), FRACTION) == [
        "insufficient_cpu"
    ]


def test_free_memory_boundary_uses_allocatable_fraction() -> None:
    facts = node()
    assert allocatable_memory_mib(facts, FRACTION) == Decimal("14745.6")
    reserved = Reserved(Decimal(0), 13000, False, 1)
    assert placement_violations(facts, reserved, request(memory_mib=1745), FRACTION) == []
    assert placement_violations(facts, reserved, request(memory_mib=1746), FRACTION) == [
        "insufficient_memory"
    ]
