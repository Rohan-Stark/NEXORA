import asyncio
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from docker_fake import FakeDockerClient
from docker_support import NO_RETRY_DELAY, make_context

from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.exceptions import ExecutionFailure
from nexora_agent.execution.context import ResourceLimits
from nexora_agent.execution.docker.container_builder import (
    LABEL_ATTEMPT,
    LABEL_NODE,
    LABEL_OWNER,
    LABEL_TASK,
    ContainerBuilder,
    ContainerPolicy,
    plan_container_command,
)
from nexora_agent.execution.docker.errors import ImageNotFound, ImagePullError, ImageRejected
from nexora_agent.execution.docker.image_manager import (
    ImageManager,
    PullPolicy,
    repository_of,
)

pytestmark = pytest.mark.unit


def builder(**policy: object) -> ContainerBuilder:
    return ContainerBuilder(ContainerPolicy(owner="o1", **policy), host_cpus=4)  # type: ignore[arg-type]


# -- container builder ------------------------------------------------------------------------


def test_the_default_policy_is_the_restrictive_one(tmp_path: Path) -> None:
    spec = builder().build(make_context(tmp_path), image="python:3.12")

    assert spec.read_only and spec.user == "65534:65534"
    assert spec.network_mode == "none"
    assert spec.cap_drop == ("ALL",) and spec.security_opt == ("no-new-privileges",)
    assert spec.init and not spec.gpu
    assert spec.pids_limit == 256
    assert spec.memory_bytes == 512 * 1024 * 1024
    assert set(spec.tmpfs) == {"/tmp", "/workspace"}  # noqa: S108
    assert "size=256m" in spec.tmpfs["/workspace"] and "noexec" in spec.tmpfs["/tmp"]  # noqa: S108
    assert spec.working_dir == "/workspace"


def test_labels_identify_the_task_and_the_owning_agent(tmp_path: Path) -> None:
    node = uuid4()
    context = replace(make_context(tmp_path, attempt=3), node_id=node)
    spec = builder().build(context, image="python:3.12")

    assert spec.labels[LABEL_TASK] == str(context.task_id)
    assert spec.labels[LABEL_ATTEMPT] == "3"
    assert spec.labels[LABEL_OWNER] == "o1"
    assert spec.labels[LABEL_NODE] == str(node)
    assert spec.name.startswith(f"nexora-{str(context.task_id)[:8]}-3-")


def test_names_are_unique_per_build(tmp_path: Path) -> None:
    context = make_context(tmp_path)
    names = {builder().build(context, image="python:3.12").name for _ in range(20)}
    assert len(names) == 20


def test_limits_are_clamped_to_the_host_and_the_policy(tmp_path: Path) -> None:
    context = make_context(tmp_path, limits=ResourceLimits(cpu_cores=64, memory_mib=8192))

    spec = builder(max_cpu_cores=2.0, max_memory_mib=1024).build(context, image="python:3.12")

    assert spec.cpu_cores == 2.0
    assert spec.memory_bytes == 1024 * 1024 * 1024
    assert builder().build(context, image="python:3.12").cpu_cores == 4.0  # host has 4 cpus


@pytest.mark.parametrize(
    "limits",
    [ResourceLimits(cpu_cores=0), ResourceLimits(cpu_cores=-1), ResourceLimits(memory_mib=8)],
)
def test_unusable_limits_are_refused(tmp_path: Path, limits: ResourceLimits) -> None:
    with pytest.raises(ExecutionFailure) as failure:
        builder().build(make_context(tmp_path, limits=limits), image="python:3.12")
    assert failure.value.code == "limits_invalid"


def test_bad_environment_names_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ExecutionFailure) as failure:
        builder().build(make_context(tmp_path, environment={"BAD-NAME": "x"}), image="python:3.12")
    assert failure.value.code == "environment_invalid"


def test_the_task_environment_gets_the_nexora_markers_and_nothing_from_the_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "leak")
    context = make_context(tmp_path, environment={"MODE": "test"})

    spec = builder().build(context, image="python:3.12")

    assert spec.environment["MODE"] == "test"
    assert spec.environment["NEXORA_ATTEMPT"] == "1"
    assert "AWS_SECRET_ACCESS_KEY" not in spec.environment


def test_a_task_cannot_overwrite_the_reserved_markers(tmp_path: Path) -> None:
    context = make_context(tmp_path, environment={"NEXORA_TASK_ID": "spoofed"})

    spec = builder().build(context, image="python:3.12")

    assert spec.environment["NEXORA_TASK_ID"] == str(context.task_id)


def test_gpu_is_passed_through_only_when_requested(tmp_path: Path) -> None:
    assert not builder().build(make_context(tmp_path), image="python:3.12").gpu
    gpu = make_context(tmp_path, limits=ResourceLimits(gpu=True))
    assert builder().build(gpu, image="python:3.12").gpu


@pytest.mark.parametrize("mode", ["host", "container:abc", "container"])
def test_host_and_shared_networking_are_not_possible(mode: str) -> None:
    with pytest.raises(ValueError, match="not allowed"):
        ContainerPolicy(network_mode=mode)


@pytest.mark.parametrize("user", ["root; rm", "a b", "$(id)"])
def test_the_container_user_must_be_a_plain_name_or_id(user: str) -> None:
    with pytest.raises(ValueError, match="container user"):
        ContainerPolicy(user=user)


def test_a_policy_with_a_user_none_uses_the_image_default(tmp_path: Path) -> None:
    spec = builder(user=None).build(make_context(tmp_path), image="python:3.12")
    assert spec.user is None


def test_the_limits_report_lists_what_was_applied(tmp_path: Path) -> None:
    b = builder()
    report = b.limits_report(b.build(make_context(tmp_path), image="python:3.12"))
    assert report == {
        "cpu_cores": 1.0,
        "memory_mib": 512,
        "pids": 256,
        "disk_mib": 256,
        "network": "none",
        "read_only": True,
        "user": "65534:65534",
        "gpu": False,
    }


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ((), None),
        (("python", "-c", "print(1)"), ("python", "-c", "print(1)")),
        (("echo hi && ls",), ("/bin/sh", "-c", "echo hi && ls")),
        (("ls",), ("ls",)),
    ],
)
def test_commands_are_planned_for_the_container(
    command: tuple[str, ...], expected: tuple[str, ...] | None
) -> None:
    assert plan_container_command(command) == expected


# -- image manager ----------------------------------------------------------------------------


def manager(client: FakeDockerClient, **kwargs: object) -> ImageManager:
    return ImageManager(client, retry=NO_RETRY_DELAY, metrics=RuntimeMetrics(), **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("reference", "repository"),
    [
        ("python:3.12", "python"),
        ("python", "python"),
        ("docker.io/library/python:3.12", "python"),
        ("ghcr.io/acme/tool:v1", "ghcr.io/acme/tool"),
        ("node@sha256:" + "b" * 64, "node"),
        ("localhost:5000/team/app:v2", "localhost:5000/team/app"),
    ],
)
def test_the_repository_is_extracted_for_the_allow_list(reference: str, repository: str) -> None:
    assert repository_of(reference) == repository


@pytest.mark.parametrize(
    "reference", ["python:3.12", "node:lts", "ubuntu:latest", "docker.io/library/python:3.12"]
)
def test_the_initial_images_are_allowed(reference: str) -> None:
    assert manager(FakeDockerClient()).validate(reference) == reference


@pytest.mark.parametrize(
    "reference",
    [
        "alpine:3",
        "evil/miner",
        "ghcr.io/acme/tool:v1",
        "",
        "has space",
        "UPPER:1",
        "python:" + "x" * 200,
    ],
)
def test_other_images_and_malformed_references_are_rejected(reference: str) -> None:
    with pytest.raises(ImageRejected):
        manager(FakeDockerClient()).validate(reference)


def test_the_allow_list_is_configuration_not_code() -> None:
    images = manager(FakeDockerClient(), allowed=("ghcr.io/acme/*", "alpine"))

    assert images.validate("ghcr.io/acme/tool:v1")
    assert images.validate("alpine:3")
    with pytest.raises(ImageRejected):
        images.validate("python:3.12")
    assert manager(FakeDockerClient(), allowed=("*",)).validate("anything/at-all:1")


async def test_a_present_image_is_not_pulled() -> None:
    client = FakeDockerClient()
    images = manager(client)

    resolved = await images.ensure("python:3.12")

    assert not resolved.pulled and client.pulls == []
    assert await images.exists("python:3.12") and not await images.exists("python:9")


async def test_a_missing_image_is_pulled_and_the_callback_fires_first() -> None:
    client = FakeDockerClient(images=())
    order: list[str] = []
    images = manager(client)

    resolved = await images.ensure("python:3.12", on_pull=lambda: order.append("pull-start"))

    assert resolved.pulled and resolved.pull_seconds is not None
    assert order == ["pull-start"] and client.pulls == ["python:3.12"]


async def test_the_always_policy_pulls_every_time_and_never_never_pulls() -> None:
    client = FakeDockerClient()
    always = manager(client, policy=PullPolicy.ALWAYS)
    await always.ensure("python:3.12")
    await always.ensure("python:3.12")
    assert client.pulls == ["python:3.12"] * 2

    offline = manager(FakeDockerClient(images=()), policy=PullPolicy.NEVER)
    with pytest.raises(ImageNotFound, match="never"):
        await offline.ensure("python:3.12")


async def test_update_refreshes_a_cached_image() -> None:
    client = FakeDockerClient()
    images = manager(client)

    resolved = await images.update("python:3.12")

    assert resolved.pulled and client.pulls == ["python:3.12"]


async def test_transient_pull_errors_are_retried_and_permanent_ones_are_not() -> None:
    transient = FakeDockerClient(images=())
    transient.pull_errors = [ImagePullError("reset")]
    assert (await manager(transient).ensure("python:3.12")).pulled
    assert transient.pulls == ["python:3.12"] * 2

    permanent = FakeDockerClient(images=())
    permanent.pull_errors = [ImagePullError("denied", permanent=True)]
    with pytest.raises(ImagePullError):
        await manager(permanent).ensure("python:3.12")
    assert permanent.pulls == ["python:3.12"]


async def test_concurrent_requests_for_one_image_pull_it_once() -> None:
    client = FakeDockerClient(images=(), pull_delay=0.05)
    images = manager(client)

    await asyncio.gather(*(images.ensure("python:3.12") for _ in range(5)))

    assert client.pulls == ["python:3.12"]


async def test_usage_is_tracked_per_image() -> None:
    client = FakeDockerClient(images=())
    metrics = RuntimeMetrics()
    images = ImageManager(client, retry=NO_RETRY_DELAY, metrics=metrics)

    await images.ensure("python:3.12")
    await images.ensure("python:3.12")
    await images.ensure("node:lts")

    usage = {item.reference: item for item in images.usage()}
    assert usage["python:3.12"].uses == 2 and usage["python:3.12"].pulls == 1
    assert usage["python:3.12"].last_used_at is not None
    assert usage["python:3.12"].image_id == "sha256:python:3.12"
    assert usage["node:lts"].pulls == 1
    assert metrics.image_pull_count == 2
    assert metrics.durations["container_pull_time"].count == 2
