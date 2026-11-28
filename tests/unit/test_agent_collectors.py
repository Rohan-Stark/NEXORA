import errno
import socket
import subprocess
import uuid
from collections import namedtuple
from pathlib import Path
from typing import Any

import pytest
from agent_support import quick_collector

from nexora_agent.app import osdep
from nexora_agent.collectors import (
    CollectionStatus,
    GpuStatus,
    collect_cpu,
    collect_disk,
    collect_docker,
    collect_gpu,
    collect_memory,
    collect_network,
    collect_system,
)
from nexora_agent.collectors.gpu import parse_nvidia_smi, read_gpu_usage_percent
from nexora_agent.collectors.network import route_probe
from nexora_agent.collectors.snapshot import NodeHardwareSnapshot
from nexora_agent.collectors.system import derive_machine_id, resolve_machine_id
from nexora_agent.exceptions import UnsupportedPlatform

pytestmark = pytest.mark.unit

Usage = namedtuple("Usage", "total used free percent")
Partition = namedtuple("Partition", "mountpoint fstype")
Address = namedtuple("Address", "family address")
Stats = namedtuple("Stats", "isup")


# -- CPU, memory: real measurements ----------------------------------------------------------


def test_cpu_discovery_reports_a_plausible_machine() -> None:
    cpu = collect_cpu()
    assert cpu.logical_count >= 1
    assert cpu.physical_count is None or 1 <= cpu.physical_count <= cpu.logical_count
    assert cpu.model
    assert cpu.frequency_mhz is None or cpu.frequency_mhz > 0


def test_memory_discovery_reports_consistent_numbers() -> None:
    memory = collect_memory()
    assert memory.total_mib >= 64
    assert 0 < memory.available_mib <= memory.total_mib
    assert 0.0 <= memory.used_percent <= 100.0


# -- Disk ----------------------------------------------------------------------------------


def test_disk_discovery_measures_the_work_directory_filesystem(tmp_path: Path) -> None:
    disk = collect_disk(tmp_path / "does" / "not" / "exist")
    assert disk.status is CollectionStatus.OK
    assert disk.total_bytes > 0
    assert 0 < disk.free_bytes <= disk.total_bytes
    assert 0.0 <= disk.used_percent <= 100.0
    assert disk.partitions


def test_disk_skips_unreadable_mounts_but_keeps_the_rest(tmp_path: Path) -> None:
    def usage(path: str) -> Usage:
        if path == "E:\\":
            raise PermissionError(errno.EACCES, "denied")
        return Usage(1000, 400, 600, 40.0)

    disk = collect_disk(
        tmp_path,
        usage_reader=usage,
        partitions_reader=lambda: [Partition("C:\\", "NTFS"), Partition("E:\\", "")],
    )
    assert [p.mount for p in disk.partitions] == ["C:\\"]
    assert disk.skipped_mounts == ["E:\\"]
    assert disk.used_percent == 40.0


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (PermissionError(errno.EACCES, "denied"), CollectionStatus.PERMISSION_DENIED),
        (OSError(errno.EIO, "io error"), CollectionStatus.UNAVAILABLE),
    ],
)
def test_disk_degrades_when_the_work_directory_cannot_be_read(
    tmp_path: Path, error: OSError, expected: CollectionStatus
) -> None:
    def usage(path: str) -> Usage:
        raise error

    disk = collect_disk(tmp_path, usage_reader=usage, partitions_reader=lambda: [])
    assert disk.status is expected
    assert disk.total_bytes == 0


def test_disk_survives_a_failing_partition_listing(tmp_path: Path) -> None:
    def partitions() -> list[Any]:
        raise PermissionError(errno.EACCES, "denied")

    disk = collect_disk(
        tmp_path, usage_reader=lambda p: Usage(10, 5, 5, 50.0), partitions_reader=partitions
    )
    assert disk.partitions == []
    assert disk.status is CollectionStatus.OK


# -- GPU -----------------------------------------------------------------------------------


NVIDIA_OUTPUT = "NVIDIA GeForce RTX 4090, 24564\nNVIDIA GeForce RTX 4090, 24564\n"


def test_parse_nvidia_smi_handles_blank_and_partial_lines() -> None:
    assert parse_nvidia_smi("A100, 40960\n\nT4\nodd, [N/A]\n") == [
        ("A100", 40960),
        ("T4", None),
        ("odd", None),
    ]


def test_gpu_present_when_nvidia_smi_lists_devices() -> None:
    gpu = collect_gpu(lambda args, timeout: NVIDIA_OUTPUT)
    assert gpu.present
    assert gpu.status is GpuStatus.PRESENT
    assert gpu.model == "NVIDIA GeForce RTX 4090"
    assert gpu.count == 2
    assert gpu.memory_mib == 24564
    assert gpu.vendor == "NVIDIA"


def test_no_gpu_present_is_not_an_error() -> None:
    def runner(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    gpu = collect_gpu(runner, adapters=lambda _runner: [])
    assert gpu.status is GpuStatus.NOT_PRESENT
    assert not gpu.present
    assert gpu.model is None


def test_unsupported_gpu_is_reported_but_not_schedulable() -> None:
    def runner(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    gpu = collect_gpu(
        runner, adapters=lambda _runner: ["AMD Radeon RX 7900", "Microsoft Basic Display Adapter"]
    )
    assert gpu.status is GpuStatus.UNSUPPORTED
    assert not gpu.present
    assert gpu.other_adapters == ["AMD Radeon RX 7900"]
    assert gpu.model is None


def test_only_a_basic_display_adapter_counts_as_no_gpu() -> None:
    def runner(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    gpu = collect_gpu(runner, adapters=lambda _runner: ["Microsoft Basic Display Adapter"])
    assert gpu.status is GpuStatus.NOT_PRESENT


def test_gpu_permission_error_is_reported() -> None:
    def runner(args: Any, timeout: float) -> str:
        raise PermissionError(errno.EACCES, "Permission denied")

    gpu = collect_gpu(runner)
    assert gpu.status is GpuStatus.PERMISSION_DENIED
    assert not gpu.present
    assert "Permission denied" in (gpu.detail or "")


def test_gpu_permission_error_while_probing_adapters() -> None:
    def runner(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    def adapters(_runner: Any) -> list[str]:
        raise PermissionError(errno.EACCES, "no access to /sys")

    assert collect_gpu(runner, adapters=adapters).status is GpuStatus.PERMISSION_DENIED


def test_adapter_probe_failure_means_no_gpu_tooling() -> None:
    def runner(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    def adapters(_runner: Any) -> list[str]:
        raise subprocess.CalledProcessError(1, "probe")

    assert collect_gpu(runner, adapters=adapters).status is GpuStatus.NOT_PRESENT


@pytest.mark.parametrize(
    ("error", "needle"),
    [
        (subprocess.TimeoutExpired("nvidia-smi", 10), "timed out"),
        (subprocess.CalledProcessError(9, "nvidia-smi"), "CalledProcessError"),
        (OSError(errno.EIO, "io"), "OSError"),
    ],
)
def test_broken_nvidia_tooling_is_an_error_status(error: Exception, needle: str) -> None:
    def runner(args: Any, timeout: float) -> str:
        raise error

    gpu = collect_gpu(runner)
    assert gpu.status is GpuStatus.ERROR
    assert needle in (gpu.detail or "")


def test_empty_nvidia_output_means_no_devices() -> None:
    assert collect_gpu(lambda a, t: "\n").status is GpuStatus.NOT_PRESENT


def test_gpu_usage_is_clamped_or_none() -> None:
    assert read_gpu_usage_percent(lambda a, t: "37\n") == 37.0
    assert read_gpu_usage_percent(lambda a, t: "140\n") == 100.0
    assert read_gpu_usage_percent(lambda a, t: "[N/A]\n") is None
    assert read_gpu_usage_percent(lambda a, t: "") is None

    def broken(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    assert read_gpu_usage_percent(broken) is None


def test_real_gpu_probe_on_this_machine_is_self_consistent() -> None:
    gpu = collect_gpu()
    assert gpu.present == (gpu.status is GpuStatus.PRESENT)
    if gpu.present:
        assert gpu.model
    else:
        assert gpu.model is None


# -- System and machine identity ------------------------------------------------------------


def test_system_discovery_matches_the_python_runtime(tmp_path: Path) -> None:
    system = collect_system(tmp_path / "machine-id")
    assert system.hostname
    assert system.os_type in ("windows", "linux", "macos")
    assert system.arch in ("x86_64", "arm64")
    assert uuid.UUID(system.machine_id)
    assert system.os_version


def test_machine_id_is_stable_and_never_the_raw_os_identifier(tmp_path: Path) -> None:
    first = collect_system(tmp_path / "a").machine_id
    second = collect_system(tmp_path / "b").machine_id
    assert first == second
    raw = osdep.read_machine_id()
    if raw:
        assert raw.lower() not in first


def test_machine_id_derivation_is_case_and_space_insensitive() -> None:
    assert derive_machine_id(" ABC-123 ") == derive_machine_id("abc-123")
    assert derive_machine_id("abc-123") != derive_machine_id("abc-124")


def test_machine_id_falls_back_to_a_persisted_uuid(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "machine-id"
    first, source = resolve_machine_id(path, reader=lambda: None)
    second, again = resolve_machine_id(path, reader=lambda: None)
    assert source == again == "generated"
    assert first == second
    assert uuid.UUID(first)


def test_corrupt_fallback_file_is_replaced(tmp_path: Path) -> None:
    path = tmp_path / "machine-id"
    path.write_text("not-a-uuid", encoding="ascii")
    value, _ = resolve_machine_id(path, reader=lambda: None)
    assert uuid.UUID(value)
    assert path.read_text(encoding="ascii") == value


@pytest.mark.parametrize("system", ["FreeBSD", "SunOS", ""])
def test_unsupported_operating_systems_are_rejected(system: str) -> None:
    with pytest.raises(UnsupportedPlatform) as caught:
        osdep.os_name(system)
    assert caught.value.code == "platform_unsupported"


@pytest.mark.parametrize(
    ("machine", "expected"),
    [("AMD64", "x86_64"), ("x86_64", "x86_64"), ("arm64", "arm64"), ("aarch64", "arm64")],
)
def test_architecture_names_are_normalised(machine: str, expected: str) -> None:
    assert osdep.arch_name(machine) == expected


def test_unsupported_architecture_is_rejected() -> None:
    with pytest.raises(UnsupportedPlatform):
        osdep.arch_name("riscv64")


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("win32", {"LOCALAPPDATA": "C:/Users/a/AppData/Local"}, "Nexora/agent"),
        ("darwin", {"HOME": "/Users/a"}, "Library/Application Support/Nexora/agent"),
        ("linux", {"HOME": "/home/a"}, ".local/state/nexora-agent"),
        ("linux", {"HOME": "/home/a", "XDG_STATE_HOME": "/x/state"}, "nexora-agent"),
    ],
)
def test_default_state_directory_follows_platform_conventions(
    platform: str, env: dict[str, str], expected: str
) -> None:
    assert Path(expected).as_posix() in osdep.default_state_dir(env, platform).as_posix()


# -- Network ---------------------------------------------------------------------------------


def test_real_network_discovery_has_a_usable_primary_address() -> None:
    network = collect_network()
    assert network.interfaces
    assert (
        socket.inet_pton(socket.AF_INET, network.primary_ip)
        if ":" not in network.primary_ip
        else True
    )


def test_primary_address_prefers_the_route_to_the_coordinator() -> None:
    network = collect_network(
        "coordinator.test",
        addresses_reader=lambda: {"eth0": [Address(socket.AF_INET, "10.0.0.5")]},
        stats_reader=lambda: {"eth0": Stats(True)},
        probe=lambda host: "100.64.0.9",
    )
    assert network.primary_ip == "100.64.0.9"
    assert network.interfaces[0].addresses == ["10.0.0.5"]


def test_primary_address_falls_back_to_an_up_interface() -> None:
    network = collect_network(
        "coordinator.test",
        addresses_reader=lambda: {
            "lo": [Address(socket.AF_INET, "127.0.0.1")],
            "down0": [Address(socket.AF_INET, "10.9.9.9")],
            "eth0": [
                Address(socket.AF_INET6, "fe80::1%eth0"),
                Address(socket.AF_INET, "192.168.1.7"),
            ],
        },
        stats_reader=lambda: {"lo": Stats(True), "down0": Stats(False), "eth0": Stats(True)},
        probe=lambda host: None,
    )
    assert network.primary_ip == "192.168.1.7"
    assert network.status is CollectionStatus.OK


def test_loopback_route_is_not_reported_as_the_node_address() -> None:
    network = collect_network(
        "127.0.0.1",
        addresses_reader=lambda: {"eth0": [Address(socket.AF_INET, "192.168.5.5")]},
        stats_reader=lambda: {"eth0": Stats(True)},
        probe=lambda host: "127.0.0.1",
    )
    assert network.primary_ip == "192.168.5.5"


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (PermissionError(errno.EACCES, "denied"), CollectionStatus.PERMISSION_DENIED),
        (OSError(errno.EIO, "io"), CollectionStatus.UNAVAILABLE),
    ],
)
def test_network_discovery_degrades_to_loopback(error: OSError, status: CollectionStatus) -> None:
    def addresses() -> dict[str, Any]:
        raise error

    network = collect_network(
        None, addresses_reader=addresses, stats_reader=lambda: {}, probe=lambda host: None
    )
    assert network.primary_ip == "127.0.0.1"
    assert network.status is status
    assert network.interfaces == []


def test_route_probe_returns_none_for_an_unresolvable_host() -> None:
    assert route_probe("host.invalid") is None


def test_route_probe_finds_the_loopback_route() -> None:
    assert route_probe("127.0.0.1") == "127.0.0.1"


# -- Docker -----------------------------------------------------------------------------------


class _Client:
    def __init__(self, ping: Exception | None = None, close: Exception | None = None) -> None:
        self._ping = ping
        self._close = close
        self.closed = False

    def ping(self) -> bool:
        if self._ping:
            raise self._ping
        return True

    def version(self) -> dict[str, str]:
        return {"Version": "27.3.1"}

    def close(self) -> None:
        self.closed = True
        if self._close:
            raise self._close


def test_docker_reachable_reports_version_and_closes_the_client() -> None:
    client = _Client()
    info = collect_docker(lambda: client)
    assert (info.available, info.version) == (True, "27.3.1")
    assert client.closed


def test_docker_permission_error_is_a_condition_not_a_crash() -> None:
    info = collect_docker(lambda: _Client(ping=PermissionError(errno.EACCES, "denied")))
    assert not info.available
    assert "permission denied" in (info.detail or "")


def test_docker_unreachable_is_a_condition_not_a_crash() -> None:
    def factory() -> _Client:
        raise ConnectionError("no daemon")

    info = collect_docker(factory)
    assert not info.available
    assert "ConnectionError" in (info.detail or "")


def test_docker_close_failure_is_ignored() -> None:
    info = collect_docker(lambda: _Client(close=RuntimeError("boom")))
    assert info.available


def test_real_docker_probe_never_raises() -> None:
    info = collect_docker()
    assert isinstance(info.available, bool)


# -- Snapshot ----------------------------------------------------------------------------------


def test_snapshot_combines_every_collector(tmp_path: Path) -> None:
    snapshot = quick_collector(tmp_path).collect()
    assert isinstance(snapshot, NodeHardwareSnapshot)
    assert snapshot.cpu.logical_count >= 1
    assert snapshot.memory.total_mib >= 64
    assert snapshot.disk.total_bytes > 0
    assert snapshot.network.primary_ip
    assert snapshot.system.machine_id
    assert not snapshot.gpu.present
    assert any(w.startswith("docker:") for w in snapshot.warnings)
    assert snapshot.model_dump(mode="json")["system"]["hostname"]


def test_snapshot_warns_about_degraded_probes(tmp_path: Path) -> None:
    snapshot = quick_collector(tmp_path).collect()
    degraded = snapshot.model_copy(update={"warnings": []})
    assert degraded.warnings == []
    rebuilt = NodeHardwareSnapshot.from_parts(
        system=snapshot.system.model_copy(update={"status": CollectionStatus.UNAVAILABLE}),
        cpu=snapshot.cpu,
        memory=snapshot.memory,
        gpu=collect_gpu(
            lambda a, t: "",
        ),
        disk=snapshot.disk.model_copy(update={"status": CollectionStatus.PERMISSION_DENIED}),
        network=snapshot.network,
        docker=snapshot.docker,
    )
    assert any("system discovery degraded" in w for w in rebuilt.warnings)
    assert any("disk discovery degraded: permission_denied" in w for w in rebuilt.warnings)
    assert any(w.startswith("gpu:") for w in rebuilt.warnings)
