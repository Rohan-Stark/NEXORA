from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from docker.errors import APIError, NotFound
from docker.errors import ImageNotFound as SdkImageNotFound
from docker.models.containers import RUN_CREATE_KWARGS, RUN_HOST_CONFIG_KWARGS
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ReadTimeout

from nexora_agent.execution.docker.docker_client import (
    SdkDockerClient,
    _parse_frame,
    _parse_time,
    parse_reference,
)
from nexora_agent.execution.docker.errors import (
    ContainerCreateError,
    ContainerNotFound,
    ContainerStartError,
    DockerError,
    DockerTimeout,
    DockerUnavailable,
    ImageNotFound,
    ImagePullError,
)
from nexora_agent.execution.docker.models import ContainerSpec
from nexora_agent.execution.monitoring.container_metrics import parse_stats

pytestmark = pytest.mark.unit


def api_error(status: int, text: str = "boom") -> APIError:
    return APIError(text, response=SimpleNamespace(status_code=status, reason=""), explanation=text)


def sdk_client(sdk: Any) -> SdkDockerClient:
    return SdkDockerClient(client_factory=lambda: sdk, max_threads=4)


def spec(**overrides: Any) -> ContainerSpec:
    values: dict[str, Any] = {
        "name": "nexora-test",
        "image": "python:3.12",
        "command": ("python", "-c", "print(1)"),
        "environment": {"A": "1"},
        "labels": {"nexora.managed": "true"},
        "working_dir": "/workspace",
        "user": "65534:65534",
        "cpu_cores": 1.5,
        "memory_bytes": 256 * 1024 * 1024,
        "pids_limit": 128,
        "read_only": True,
        "tmpfs": {"/tmp": "rw,noexec,size=64m"},  # noqa: S108
        "network_mode": "none",
        "cap_drop": ("ALL",),
        "security_opt": ("no-new-privileges",),
    }
    values.update(overrides)
    return ContainerSpec(**values)


# -- pure helpers -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("python:3.12", ("python", "3.12")),
        ("python", ("python", "latest")),
        ("localhost:5000/team/app", ("localhost:5000/team/app", "latest")),
        ("localhost:5000/team/app:v2", ("localhost:5000/team/app", "v2")),
        ("python@sha256:" + "a" * 64, ("python@sha256:" + "a" * 64, "")),
    ],
)
def test_references_split_into_repository_and_tag(
    reference: str, expected: tuple[str, str]
) -> None:
    assert parse_reference(reference) == expected


def test_timestamps_are_parsed_to_microseconds() -> None:
    parsed = _parse_time("2026-03-04T05:06:07.123456789Z")
    assert parsed == datetime(2026, 3, 4, 5, 6, 7, 123456, tzinfo=UTC)
    assert _parse_time("0001-01-01T00:00:00Z") is None
    assert _parse_time("nonsense") is None
    assert _parse_time(None) is None


def test_log_frames_carry_their_timestamp() -> None:
    frame = _parse_frame(b"2026-03-04T05:06:07.123456789Z hello world\n")
    assert frame.data == b"hello world\n"
    assert frame.timestamp is not None and frame.timestamp.year == 2026
    plain = _parse_frame(b"no timestamp here\n")
    assert plain.timestamp is None and plain.data == b"no timestamp here\n"


def test_docker_stats_are_converted() -> None:
    raw = {
        "cpu_stats": {
            "cpu_usage": {"total_usage": 300},
            "system_cpu_usage": 2000,
            "online_cpus": 2,
        },
        "precpu_stats": {"cpu_usage": {"total_usage": 100}, "system_cpu_usage": 1000},
        "memory_stats": {
            "usage": 100 * 1024 * 1024,
            "limit": 200 * 1024 * 1024,
            "stats": {"inactive_file": 20 * 1024 * 1024},
        },
        "pids_stats": {"current": 7},
        "networks": {
            "eth0": {"rx_bytes": 10, "tx_bytes": 20},
            "eth1": {"rx_bytes": 1, "tx_bytes": 2},
        },
    }
    stats = parse_stats(raw)
    assert stats.cpu_percent == pytest.approx(40.0)
    assert stats.memory_bytes == 80 * 1024 * 1024
    assert stats.memory_fraction == pytest.approx(0.4)
    assert stats.pids == 7
    assert (stats.net_rx_bytes, stats.net_tx_bytes) == (11, 22)
    empty = parse_stats({})
    assert empty.cpu_percent == 0.0 and empty.memory_bytes == 0 and empty.memory_fraction == 0.0


# -- runtime ----------------------------------------------------------------------------------


async def test_ping_reports_a_reachable_daemon() -> None:
    sdk = MagicMock()
    sdk.info.return_value = {"NCPU": 4, "MemTotal": 8_000_000_000}
    sdk.version.return_value = {"Version": "27.1.0"}

    info = await sdk_client(sdk).ping()

    assert info.available and info.version == "27.1.0" and info.cpus == 4


async def test_ping_reports_an_unreachable_daemon_instead_of_raising() -> None:
    sdk = MagicMock()
    sdk.ping.side_effect = RequestsConnectionError("refused")

    info = await sdk_client(sdk).ping()

    assert not info.available and "unreachable" in (info.detail or "")


async def test_a_daemon_outage_becomes_docker_unavailable() -> None:
    sdk = MagicMock()
    sdk.containers.get.side_effect = RequestsConnectionError("down")

    with pytest.raises(DockerUnavailable):
        await sdk_client(sdk).inspect_container("abc")


async def test_a_slow_daemon_becomes_a_timeout() -> None:
    sdk = MagicMock()
    sdk.containers.get.side_effect = ReadTimeout("slow")

    with pytest.raises(DockerTimeout):
        await sdk_client(sdk).inspect_container("abc")


async def test_an_api_error_becomes_a_docker_error_with_its_status() -> None:
    sdk = MagicMock()
    sdk.containers.list.side_effect = api_error(500, "daemon exploded")

    with pytest.raises(DockerError) as error:
        await sdk_client(sdk).list_containers(["a=b"])

    assert error.value.context["status"] == 500


# -- images -----------------------------------------------------------------------------------


async def test_an_existing_image_is_described_and_a_missing_one_is_none() -> None:
    sdk = MagicMock()
    image = MagicMock(
        id="sha256:abc", attrs={"Id": "sha256:abc", "RepoDigests": ["python@sha256:1"], "Size": 10}
    )
    sdk.images.get.side_effect = [image, SdkImageNotFound("nope")]
    client = sdk_client(sdk)

    found = await client.inspect_image("python:3.12")
    missing = await client.inspect_image("python:0")

    assert (
        found is not None
        and found.image_id == "sha256:abc"
        and found.digests == ("python@sha256:1",)
    )
    assert missing is None


async def test_pull_streams_until_the_end_and_returns_the_image() -> None:
    sdk = MagicMock()
    sdk.api.pull.return_value = iter([{"status": "Pulling"}, {"status": "Done"}])
    sdk.images.get.return_value = MagicMock(id="sha256:x", attrs={"Id": "sha256:x"})

    info = await sdk_client(sdk).pull_image("python:3.12", timeout_seconds=30)

    assert info.image_id == "sha256:x"
    sdk.api.pull.assert_called_once_with("python", tag="3.12", stream=True, decode=True)


@pytest.mark.parametrize(
    ("message", "permanent"),
    [
        ("manifest unknown", True),
        ("pull access denied for x, repository does not exist", True),
        ("unauthorized: authentication required", True),
        ("net/http: TLS handshake timeout", False),
        ("connection reset by peer", False),
    ],
)
async def test_pull_errors_are_classified_as_permanent_or_transient(
    message: str, permanent: bool
) -> None:
    sdk = MagicMock()
    sdk.api.pull.return_value = iter([{"status": "Pulling"}, {"error": message}])

    with pytest.raises(ImagePullError) as error:
        await sdk_client(sdk).pull_image("python:3.12", timeout_seconds=30)

    assert error.value.permanent is permanent
    assert error.value.retryable is (not permanent)


async def test_a_registry_404_is_a_permanent_pull_failure() -> None:
    sdk = MagicMock()
    sdk.api.pull.side_effect = api_error(404, "not found")

    with pytest.raises(ImagePullError) as error:
        await sdk_client(sdk).pull_image("python:0", timeout_seconds=30)

    assert error.value.permanent


async def test_a_pull_that_takes_too_long_is_a_timeout() -> None:
    sdk = MagicMock()
    sdk.api.pull.return_value = iter([{"status": "slow"}] * 5)

    with pytest.raises(DockerTimeout, match="pulling"):
        await sdk_client(sdk).pull_image("python:3.12", timeout_seconds=-1)


# -- containers -------------------------------------------------------------------------------


async def test_a_container_is_created_with_every_isolation_option() -> None:
    sdk = MagicMock()
    sdk.containers.create.return_value = MagicMock(id="cid123")

    container_id = await sdk_client(sdk).create_container(spec())

    assert container_id == "cid123"
    options = sdk.containers.create.call_args.kwargs
    assert options["image"] == "python:3.12"
    assert options["command"] == ["python", "-c", "print(1)"]
    assert options["privileged"] is False
    assert options["read_only"] is True
    assert options["cap_drop"] == ["ALL"]
    assert options["security_opt"] == ["no-new-privileges"]
    assert options["network_mode"] == "none"
    assert options["user"] == "65534:65534"
    assert options["mem_limit"] == 256 * 1024 * 1024
    assert options["memswap_limit"] == options["mem_limit"]
    assert options["nano_cpus"] == 1_500_000_000
    assert options["pids_limit"] == 128
    assert options["init"] is True
    assert options["tmpfs"] == {"/tmp": "rw,noexec,size=64m"}  # noqa: S108
    assert options["tty"] is False and options["stdin_open"] is False
    assert options["labels"] == {"nexora.managed": "true"}
    assert options["log_config"]["Config"]["max-size"] == "10m"
    assert "device_requests" not in options
    assert options["ulimits"][0]["Name"] == "nofile"


async def test_a_gpu_task_gets_a_device_request_and_nothing_else_privileged() -> None:
    sdk = MagicMock()
    sdk.containers.create.return_value = MagicMock(id="gpu1")

    await sdk_client(sdk).create_container(spec(gpu=True))

    options = sdk.containers.create.call_args.kwargs
    assert options["device_requests"][0]["Capabilities"] == [["gpu"]]
    assert options["privileged"] is False
    assert set(options) <= set(RUN_CREATE_KWARGS) | set(RUN_HOST_CONFIG_KWARGS)


async def test_create_errors_are_mapped() -> None:
    sdk = MagicMock()
    sdk.containers.create.side_effect = SdkImageNotFound("no image")
    with pytest.raises(ImageNotFound):
        await sdk_client(sdk).create_container(spec())
    sdk.containers.create.side_effect = api_error(409, "name in use")
    with pytest.raises(ContainerCreateError):
        await sdk_client(sdk).create_container(spec())


async def test_start_errors_are_mapped() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    container.start.side_effect = api_error(400, 'exec: "x": executable file not found')
    with pytest.raises(ContainerStartError, match="executable"):
        await sdk_client(sdk).start_container("cid")
    sdk.containers.get.side_effect = NotFound("gone")
    with pytest.raises(ContainerNotFound):
        await sdk_client(sdk).start_container("cid")


async def test_stop_kill_and_remove_tolerate_already_finished_containers() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    client = sdk_client(sdk)

    container.stop.side_effect = api_error(304, "already stopped")
    await client.stop_container("cid", 5)
    container.kill.side_effect = api_error(409, "not running")
    await client.kill_container("cid")
    sdk.containers.get.side_effect = NotFound("gone")
    await client.stop_container("cid", 5)
    await client.kill_container("cid")
    await client.remove_container("cid")


async def test_a_real_stop_error_is_not_swallowed() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    container.stop.side_effect = api_error(500, "cannot stop")

    with pytest.raises(DockerError):
        await sdk_client(sdk).stop_container("cid", 5)


async def test_stop_passes_the_grace_period_and_remove_is_forced() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    client = sdk_client(sdk)

    await client.stop_container("cid", 7.9)
    await client.remove_container("cid")

    container.stop.assert_called_once_with(timeout=7)
    container.remove.assert_called_once_with(force=True, v=True)


async def test_inspect_converts_the_state() -> None:
    sdk = MagicMock()
    sdk.containers.get.return_value = MagicMock(
        attrs={
            "Id": "abc",
            "Name": "/nexora-x",
            "Created": "2026-03-04T05:06:07.000000001Z",
            "Config": {"Image": "python:3.12", "Labels": {"a": "b"}},
            "State": {
                "Status": "exited",
                "Running": False,
                "ExitCode": 137,
                "OOMKilled": True,
                "Error": "",
                "StartedAt": "2026-03-04T05:06:08.5Z",
                "FinishedAt": "2026-03-04T05:06:09Z",
            },
        }
    )

    info = await sdk_client(sdk).inspect_container("abc")

    assert info is not None
    assert (info.name, info.image, info.status) == ("nexora-x", "python:3.12", "exited")
    assert info.exit_code == 137 and info.oom_killed and not info.running
    assert info.labels == {"a": "b"}
    assert info.started_at is not None and info.finished_at is not None


async def test_inspect_of_a_missing_container_is_none() -> None:
    sdk = MagicMock()
    sdk.containers.get.side_effect = NotFound("gone")

    assert await sdk_client(sdk).inspect_container("abc") is None


async def test_a_running_container_has_no_exit_code() -> None:
    sdk = MagicMock()
    sdk.containers.get.return_value = MagicMock(
        attrs={"Id": "abc", "State": {"Status": "running", "Running": True, "ExitCode": 0}}
    )

    info = await sdk_client(sdk).inspect_container("abc")

    assert info is not None and info.running and info.exit_code is None


async def test_wait_returns_the_exit_code_or_none_while_running() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    client = sdk_client(sdk)

    container.wait.return_value = {"StatusCode": 3}
    assert await client.wait_container("cid", 1) == 3
    container.wait.side_effect = ReadTimeout("still running")
    assert await client.wait_container("cid", 1) is None
    container.wait.side_effect = RequestsConnectionError("read timed out")
    assert await client.wait_container("cid", 1) is None
    sdk.containers.get.side_effect = NotFound("gone")
    with pytest.raises(ContainerNotFound):
        await client.wait_container("cid", 1)


async def test_log_streams_yield_timestamped_frames_for_one_stream() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    container.logs.return_value = iter(
        [b"2026-03-04T05:06:07.000000001Z one\n", b"2026-03-04T05:06:07.000000002Z two\n"]
    )

    frames = [frame async for frame in sdk_client(sdk).stream_logs("cid", "stdout", since=12.5)]

    assert [frame.data for frame in frames] == [b"one\n", b"two\n"]
    options = container.logs.call_args.kwargs
    assert options["stdout"] is True and options["stderr"] is False
    assert options["follow"] is True and options["timestamps"] is True and options["since"] == 12.5


async def test_a_broken_log_stream_raises_docker_unavailable() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container

    def broken() -> Any:
        yield b"2026-03-04T05:06:07.000000001Z one\n"
        raise RequestsConnectionError("reset")

    container.logs.return_value = broken()
    seen: list[bytes] = []

    async def consume() -> None:
        async for frame in sdk_client(sdk).stream_logs("cid", "stderr"):
            seen.append(frame.data)

    with pytest.raises(DockerUnavailable):
        await consume()

    assert seen == [b"one\n"]


async def test_logs_of_a_vanished_container_end_quietly() -> None:
    sdk = MagicMock()
    sdk.containers.get.side_effect = NotFound("gone")

    assert [f async for f in sdk_client(sdk).stream_logs("cid", "stdout")] == []


async def test_stored_logs_can_be_read_per_stream() -> None:
    sdk = MagicMock()
    container = MagicMock()
    sdk.containers.get.return_value = container
    container.logs.return_value = iter([b"2026-03-04T05:06:07.000000001Z one\n"])

    frames = await sdk_client(sdk).get_logs("cid", stream="stderr", tail=10, since=5.0)

    assert [frame.data for frame in frames] == [b"one\n"]
    options = container.logs.call_args.kwargs
    assert options["stdout"] is False and options["stderr"] is True
    assert options["follow"] is False and options["tail"] == 10 and options["since"] == 5.0


async def test_stats_are_sampled_and_parsed() -> None:
    sdk = MagicMock()
    sdk.containers.get.return_value = MagicMock(
        stats=MagicMock(
            return_value={"memory_stats": {"usage": 5, "limit": 10}, "pids_stats": {"current": 2}}
        )
    )

    stats = await sdk_client(sdk).stats("cid")

    assert stats is not None and stats.memory_bytes == 5 and stats.pids == 2
    sdk.containers.get.side_effect = NotFound("gone")
    assert await sdk_client(sdk).stats("cid") is None


async def test_containers_volumes_and_networks_are_listed_by_label() -> None:
    sdk = MagicMock()
    sdk.containers.list.return_value = [
        MagicMock(attrs={"Id": "c1", "State": {"Status": "exited"}})
    ]
    sdk.volumes.list.return_value = [MagicMock(id="v1", attrs={"Labels": {"k": "v"}})]
    sdk.networks.list.return_value = [MagicMock(id="n1", attrs={"Labels": {}})]
    client = sdk_client(sdk)

    containers = await client.list_containers(["nexora.managed=true"])
    volumes = await client.list_volumes(["k=v"])
    networks = await client.list_networks(["k=v"])

    assert [item.container_id for item in containers] == ["c1"]
    assert volumes[0].labels == {"k": "v"} and networks[0].resource_id == "n1"
    sdk.containers.list.assert_called_once_with(
        all=True, filters={"label": ["nexora.managed=true"]}
    )


async def test_volumes_and_networks_are_removed_and_missing_ones_ignored() -> None:
    sdk = MagicMock()
    client = sdk_client(sdk)

    await client.remove_volume("v1")
    await client.remove_network("n1")
    sdk.volumes.get.side_effect = NotFound("gone")
    sdk.networks.get.side_effect = NotFound("gone")
    await client.remove_volume("v1")
    await client.remove_network("n1")

    sdk.networks.get.side_effect = None
    sdk.networks.get.return_value.remove.assert_called_once_with()


async def test_closing_releases_the_sdk_client() -> None:
    sdk = MagicMock()
    client = sdk_client(sdk)
    await client.ping()

    await client.close()

    sdk.close.assert_called_once_with()
