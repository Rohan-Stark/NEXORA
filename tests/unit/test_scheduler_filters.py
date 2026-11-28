from dataclasses import replace
from decimal import Decimal
from itertools import product

import pytest
from scheduler_support import POLICY, request, snapshot

from nexora_coordinator.domain.capacity import Requirements, placement_violations
from nexora_coordinator.domain.enums import NodeStatus, OsType
from nexora_coordinator.services.scheduler.enums import RejectionCode
from nexora_coordinator.services.scheduler.filters import (
    ContainerRuntimeFilter,
    CPUFilter,
    ExclusionFilter,
    FilterChain,
    GPUFilter,
    NodeHealthFilter,
    OSFilter,
    OverloadFilter,
    RAMFilter,
    TagFilter,
)

pytestmark = pytest.mark.unit


# -- NodeHealthFilter ---------------------------------------------------------------------


@pytest.mark.parametrize("status", [NodeStatus.ONLINE, NodeStatus.BUSY])
def test_online_and_busy_nodes_are_accepted(status: NodeStatus) -> None:
    result = NodeHealthFilter().evaluate(snapshot(status=status), request(), POLICY)
    assert result.passed
    assert result.codes == ()


def test_an_offline_node_is_rejected() -> None:
    result = NodeHealthFilter().evaluate(snapshot(status=NodeStatus.OFFLINE), request(), POLICY)
    assert not result.passed
    assert RejectionCode.NODE_OFFLINE in result.codes


def test_a_node_with_a_stale_heartbeat_is_rejected_even_if_marked_online() -> None:
    result = NodeHealthFilter().evaluate(
        snapshot(age=POLICY.heartbeat_stale_seconds + 1), request(), POLICY
    )
    assert result.codes == (RejectionCode.HEARTBEAT_STALE,)
    assert "last heartbeat" in result.detail


def test_a_node_without_any_heartbeat_yet_is_not_stale() -> None:
    assert NodeHealthFilter().evaluate(snapshot(age=None), request(), POLICY).passed


def test_offline_and_stale_report_both_reasons() -> None:
    node = snapshot(status=NodeStatus.OFFLINE, age=500)
    result = NodeHealthFilter().evaluate(node, request(), POLICY)
    assert set(result.codes) == {RejectionCode.NODE_OFFLINE, RejectionCode.HEARTBEAT_STALE}


# -- OSFilter ---------------------------------------------------------------------------


@pytest.mark.parametrize("os_type", list(OsType))
def test_a_task_without_an_os_requirement_runs_anywhere(os_type: OsType) -> None:
    assert OSFilter().evaluate(snapshot(os_type=os_type), request(), POLICY).passed


@pytest.mark.parametrize("os_type", list(OsType))
def test_the_matching_os_is_accepted(os_type: OsType) -> None:
    assert OSFilter().evaluate(snapshot(os_type=os_type), request(os_type=os_type), POLICY).passed


@pytest.mark.parametrize(
    ("wanted", "actual"),
    [(a, b) for a, b in product(OsType, OsType) if a is not b],
)
def test_an_incompatible_os_is_rejected(wanted: OsType, actual: OsType) -> None:
    result = OSFilter().evaluate(snapshot(os_type=actual), request(os_type=wanted), POLICY)
    assert result.codes == (RejectionCode.OS_MISMATCH,)
    assert wanted.value in result.detail


# -- CPUFilter / RAMFilter -----------------------------------------------------------------


def test_cpu_capacity_uses_the_allocatable_fraction_and_reservations() -> None:
    node = snapshot(cpu_cores=8)  # 7.2 allocatable
    assert CPUFilter().evaluate(node, request(cpu_cores=7.2), POLICY).passed
    assert not CPUFilter().evaluate(node, request(cpu_cores=7.3), POLICY).passed
    busy = snapshot(cpu_cores=8, reserved_cpu=6)
    assert CPUFilter().evaluate(busy, request(cpu_cores=1.2), POLICY).passed
    result = CPUFilter().evaluate(busy, request(cpu_cores=1.3), POLICY)
    assert result.codes == (RejectionCode.INSUFFICIENT_CPU,)


def test_ram_capacity_uses_the_allocatable_fraction_and_reservations() -> None:
    node = snapshot(ram_mib=10_000, ram_usage=None)  # 9000 allocatable
    assert RAMFilter().evaluate(node, request(memory_mib=9000), POLICY).passed
    assert not RAMFilter().evaluate(node, request(memory_mib=9001), POLICY).passed
    reserved = snapshot(ram_mib=10_000, reserved_mem=8000, ram_usage=None)
    assert not RAMFilter().evaluate(reserved, request(memory_mib=1001), POLICY).passed


def test_ram_must_also_be_free_right_now_according_to_the_latest_heartbeat() -> None:
    node = snapshot(ram_mib=10_000, ram_usage=90.0)  # 1000 MiB actually free
    assert RAMFilter().evaluate(node, request(memory_mib=999), POLICY).passed
    result = RAMFilter().evaluate(node, request(memory_mib=1500), POLICY)
    assert result.codes == (RejectionCode.INSUFFICIENT_MEMORY,)
    assert "right now" in result.detail


# -- GPUFilter --------------------------------------------------------------------------


def test_a_gpu_task_is_accepted_on_a_gpu_node() -> None:
    assert GPUFilter().evaluate(snapshot(gpu="RTX 4090"), request(gpu=True), POLICY).passed


def test_a_gpu_task_is_rejected_on_a_node_without_gpu() -> None:
    result = GPUFilter().evaluate(snapshot(), request(gpu=True), POLICY)
    assert result.codes == (RejectionCode.GPU_REQUIRED,)


def test_a_gpu_task_is_rejected_when_the_gpu_is_already_reserved() -> None:
    node = snapshot(gpu="RTX 4090", gpu_reserved=True)
    assert GPUFilter().evaluate(node, request(gpu=True), POLICY).codes == (RejectionCode.GPU_BUSY,)


def test_the_gpu_model_must_match_case_insensitively() -> None:
    node = snapshot(gpu="NVIDIA RTX 4090")
    assert GPUFilter().evaluate(node, request(gpu=True, gpu_model="nvidia rtx 4090"), POLICY).passed
    result = GPUFilter().evaluate(node, request(gpu=True, gpu_model="A100"), POLICY)
    assert result.codes == (RejectionCode.GPU_MODEL_MISMATCH,)


def test_a_task_without_gpu_ignores_gpu_state() -> None:
    node = snapshot(gpu="RTX 4090", gpu_reserved=True)
    assert GPUFilter().evaluate(node, request(), POLICY).passed


# -- TagFilter --------------------------------------------------------------------------


def test_tags_must_all_be_present() -> None:
    node = snapshot(tags=frozenset({"gpu", "build-runner"}))
    assert TagFilter().evaluate(node, request(tags=frozenset({"gpu"})), POLICY).passed
    assert TagFilter().evaluate(node, request(), POLICY).passed
    result = TagFilter().evaluate(node, request(tags=frozenset({"gpu", "high-memory"})), POLICY)
    assert result.codes == (RejectionCode.TAG_MISMATCH,)
    assert "high-memory" in result.detail


def test_nodes_without_labels_cannot_satisfy_a_tagged_task() -> None:
    assert not TagFilter().evaluate(snapshot(), request(tags=frozenset({"testing"})), POLICY).passed


# -- Runtime, overload, exclusion ---------------------------------------------------------


def test_container_runtime_is_only_required_when_the_policy_says_so() -> None:
    node = snapshot(docker=False)
    assert ContainerRuntimeFilter().evaluate(node, request(), POLICY).passed
    strict = replace(POLICY, require_container_runtime=True)
    result = ContainerRuntimeFilter().evaluate(node, request(), strict)
    assert result.codes == (RejectionCode.DOCKER_UNAVAILABLE,)
    assert ContainerRuntimeFilter().evaluate(snapshot(docker=True), request(), strict).passed


def test_overloaded_nodes_are_excluded_at_the_threshold() -> None:
    assert (
        OverloadFilter().evaluate(snapshot(cpu_usage=94.9, ram_usage=10), request(), POLICY).passed
    )
    assert not OverloadFilter().evaluate(snapshot(cpu_usage=95.0), request(), POLICY).passed
    result = OverloadFilter().evaluate(snapshot(ram_usage=99), request(), POLICY)
    assert result.codes == (RejectionCode.NODE_OVERLOADED,)
    assert (
        OverloadFilter()
        .evaluate(snapshot(cpu_usage=None, ram_usage=None), request(), POLICY)
        .passed
    )


def test_a_node_a_task_just_failed_over_from_is_excluded() -> None:
    node = snapshot("flaky")
    assert ExclusionFilter().evaluate(node, request(), POLICY).passed
    excluded = request(excluded=frozenset({node.node_id}))
    assert ExclusionFilter().evaluate(node, excluded, POLICY).codes == (
        RejectionCode.RECENTLY_FAILED,
    )


# -- FilterChain ------------------------------------------------------------------------


def test_the_chain_reports_every_failing_filter_without_short_circuiting() -> None:
    node = snapshot(os_type=OsType.WINDOWS, cpu_cores=2, ram_mib=1024, docker=False, age=400)
    chain = FilterChain()
    results = chain.run(
        node,
        request(os_type=OsType.MACOS, cpu_cores=4, memory_mib=4096, gpu=True),
        replace(POLICY, require_container_runtime=True),
    )
    failed = {code for result in results for code in result.codes}
    assert failed == {
        RejectionCode.HEARTBEAT_STALE,
        RejectionCode.DOCKER_UNAVAILABLE,
        RejectionCode.OS_MISMATCH,
        RejectionCode.GPU_REQUIRED,
        RejectionCode.INSUFFICIENT_CPU,
        RejectionCode.INSUFFICIENT_MEMORY,
    }
    assert len(results) == len(chain.names)
    assert chain.names[0] == "node_health"


def test_a_clean_node_passes_every_filter() -> None:
    results = FilterChain().run(snapshot(gpu="RTX"), request(gpu=True), POLICY)
    assert all(result.passed for result in results)


def test_a_custom_chain_can_use_a_subset() -> None:
    chain = FilterChain([OSFilter()])
    assert chain.names == ("os",)
    assert chain.run(snapshot(os_type=OsType.LINUX), request(os_type=OsType.MACOS), POLICY)[0].codes


@pytest.mark.parametrize(
    ("gpu", "gpu_reserved", "wants_gpu", "model", "cpu", "mem", "os_type", "wanted_os"),
    [
        combo
        for combo in product(
            [None, "RTX 4090"],
            [False, True],
            [False, True],
            [None, "rtx 4090", "A100"],
            [0.5, 7.0, 7.5],
            [512, 15_000],
            [OsType.LINUX, OsType.MACOS],
            [None, OsType.LINUX, OsType.WINDOWS],
        )
        if combo[3] is None or combo[2]  # a GPU model only makes sense for a GPU task
    ],
)
def test_the_chain_agrees_with_the_commit_time_constraint_check(
    gpu: str | None,
    gpu_reserved: bool,
    wants_gpu: bool,
    model: str | None,
    cpu: float,
    mem: int,
    os_type: OsType,
    wanted_os: OsType | None,
) -> None:
    """Placement filters must never accept a node that `TaskService.assign` would refuse."""
    node = snapshot(
        gpu=gpu,
        gpu_reserved=gpu_reserved,
        cpu_cores=8,
        ram_mib=16_384,
        os_type=os_type,
        ram_usage=None,
        cpu_usage=None,
    )
    task = request(gpu=wants_gpu, gpu_model=model, cpu_cores=cpu, memory_mib=mem, os_type=wanted_os)
    chain_codes = {
        code.value for result in FilterChain().run(node, task, POLICY) for code in result.codes
    }
    commit_codes = set(
        placement_violations(
            node.facts,
            node.reserved,
            Requirements(Decimal(str(cpu)), mem, wants_gpu, model, wanted_os),
            POLICY.allocatable_fraction,
            require_docker=False,
        )
    )
    assert chain_codes == commit_codes
