import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from agent_support import (
    JOIN_TOKEN,
    NODE_TOKEN,
    Reply,
    ScriptedCoordinator,
    assignment,
    error_body,
    heartbeat_reply,
    scripted_coordinator,
)
from pydantic import SecretStr
from structlog.testing import capture_logs

from nexora_agent.app.identity import NodeIdentity
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.collectors.docker import DockerInfo
from nexora_agent.communication import ApiClient
from nexora_agent.communication.models import ActiveTaskRef, HeartbeatResponse
from nexora_agent.exceptions import AgentError, HeartbeatFailure
from nexora_agent.heartbeat import HeartbeatService, UsageSampler

pytestmark = pytest.mark.unit

DOWN = Reply(503, error_body("dependency_unavailable", "later"))
FAST = RetryPolicy(3, base_delay=0.01, max_delay=0.02, jitter=0.0)


class Observer:
    def __init__(self) -> None:
        self.successes: list[HeartbeatResponse] = []
        self.failures: list[tuple[str, int]] = []
        self.rejected = 0

    def on_heartbeat_success(self, response: HeartbeatResponse) -> None:
        self.successes.append(response)

    def on_heartbeat_failure(self, error: AgentError, consecutive_failures: int) -> None:
        self.failures.append((error.code, consecutive_failures))

    def on_credentials_rejected(self) -> None:
        self.rejected += 1


class Listener:
    def __init__(self, fail: bool = False) -> None:
        self.responses: list[HeartbeatResponse] = []
        self._fail = fail

    async def handle_response(self, response: HeartbeatResponse) -> None:
        self.responses.append(response)
        if self._fail:
            raise RuntimeError("listener bug")


class Rig:
    def __init__(self, coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path) -> None:
        self.coordinator = coordinator
        self.api = api
        self.observer = Observer()
        self.metrics = RuntimeMetrics()
        self.identity = NodeIdentity(node_name="hb", node_id=uuid4())
        self.active: list[ActiveTaskRef] = []
        self.sampler = UsageSampler(
            tmp_path, gpu_present=False, docker_probe=lambda: DockerInfo(available=True)
        )
        self.service = self.make_service(0.1)

    def make_service(self, interval: float) -> HeartbeatService:
        return HeartbeatService(
            self.api,
            self.sampler,
            self.identity,
            lambda: list(self.active),
            self.metrics,
            FAST,
            interval_seconds=interval,
            observer=self.observer,
        )


@pytest_asyncio.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    with scripted_coordinator() as coordinator:
        api = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN), connect_timeout=1.0, timeout=1.0)
        api.set_node_token(SecretStr(NODE_TOKEN))
        yield Rig(coordinator, api, tmp_path)
        await api.aclose()


async def test_a_heartbeat_carries_measured_usage_the_session_and_active_tasks(rig: Rig) -> None:
    task = ActiveTaskRef(task_id=uuid4(), attempt=2)
    rig.active.append(task)
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply())
    listener = Listener()
    rig.service.add_listener(listener)
    response = await rig.service.beat()

    (request,) = rig.coordinator.requests_to("/nodes/heartbeat")
    body = request.body
    assert body["node_id"] == str(rig.identity.node_id)
    assert body["session_id"] == str(rig.identity.session_id)
    assert body["sequence"] == 1
    assert 0 <= body["cpu_usage_percent"] <= 100
    assert 0 < body["ram_usage_percent"] <= 100
    assert 0 <= body["disk_usage_percent"] <= 100
    assert body["gpu_usage_percent"] is None
    assert body["docker_available"] is True
    assert body["active_tasks"] == [{"task_id": str(task.task_id), "attempt": 2}]
    assert request.headers["Authorization"] == f"Bearer {NODE_TOKEN}"

    assert rig.metrics.heartbeat_success_count == 1
    assert rig.service.last_sent_at is not None
    assert rig.service.consecutive_failures == 0
    assert rig.observer.successes == [response]
    assert listener.responses == [response]


async def test_sequence_increases_on_every_send(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply())
    for _ in range(3):
        await rig.service.beat()
    assert [r.body["sequence"] for r in rig.coordinator.requests] == [1, 2, 3]


async def test_transient_failures_are_retried_inside_one_cycle(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", DOWN, DOWN, heartbeat_reply())
    await rig.service.beat()
    assert rig.metrics.retry_count == 2
    assert rig.metrics.heartbeat_success_count == 1
    assert rig.metrics.heartbeat_failure_count == 0
    assert [r.body["sequence"] for r in rig.coordinator.requests] == [1, 2, 3]


async def test_exhausted_retries_raise_log_and_count_a_failure(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", DOWN)
    with capture_logs() as logs, pytest.raises(HeartbeatFailure) as caught:
        await rig.service.beat()
    assert caught.value.retryable
    assert rig.metrics.heartbeat_failure_count == 1
    assert rig.service.consecutive_failures == 1
    assert rig.observer.failures == [("coordinator_unavailable", 1)]
    assert rig.observer.rejected == 0
    failed = [entry for entry in logs if entry["event"] == "heartbeat.failed"]
    assert failed
    assert failed[0]["log_level"] == "error"
    assert failed[0]["error_code"] == "coordinator_unavailable"
    with pytest.raises(HeartbeatFailure):
        await rig.service.beat()
    assert rig.service.consecutive_failures == 2
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply())
    await rig.service.beat()
    assert rig.service.consecutive_failures == 0


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_credentials_trigger_reregistration(rig: Rig, status: int) -> None:
    rig.coordinator.on("/nodes/heartbeat", Reply(status, error_body("invalid_token", "no")))
    with pytest.raises(HeartbeatFailure):
        await rig.service.beat()
    assert rig.observer.rejected == 1
    assert len(rig.coordinator.requests) == 1  # credential errors are not retried in-cycle


async def test_other_rejections_are_failures_without_reregistration(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", Reply(422, error_body("validation_failed", "bad")))
    with pytest.raises(HeartbeatFailure):
        await rig.service.beat()
    assert rig.observer.rejected == 0
    assert rig.observer.failures[0][0] == "api_rejected"


async def test_an_unregistered_node_cannot_heartbeat(rig: Rig) -> None:
    rig.identity.node_id = None
    with pytest.raises(HeartbeatFailure):
        await rig.service.beat()
    assert rig.coordinator.requests == []


async def test_a_failing_listener_does_not_break_the_heartbeat(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply())
    good = Listener()
    rig.service.add_listener(Listener(fail=True))
    rig.service.add_listener(good)
    await rig.service.beat()
    assert len(good.responses) == 1
    assert rig.metrics.heartbeat_success_count == 1


async def test_the_loop_beats_repeatedly_with_jittered_spacing_and_stops(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply())
    rig.service.interval_seconds = 0.1
    rig.service.start()
    rig.service.start()  # starting twice is harmless
    await asyncio.sleep(1.0)
    await rig.service.stop()
    count = len(rig.coordinator.requests)
    assert 4 <= count <= 12
    gaps = [
        b.at - a.at
        for a, b in zip(rig.coordinator.requests, rig.coordinator.requests[1:], strict=False)
    ]
    assert all(0.05 <= gap <= 0.4 for gap in gaps)
    await asyncio.sleep(0.3)
    assert len(rig.coordinator.requests) == count


async def test_the_loop_keeps_going_through_failures_and_recovers(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", DOWN, DOWN, DOWN, DOWN, DOWN, DOWN, heartbeat_reply())
    rig.service.interval_seconds = 0.05
    rig.service.start()
    deadline = asyncio.get_running_loop().time() + 5
    while rig.metrics.heartbeat_success_count == 0 and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.02)
    await rig.service.stop()
    assert rig.metrics.heartbeat_failure_count == 2
    assert rig.metrics.heartbeat_success_count >= 1
    assert rig.service.consecutive_failures == 0


async def test_poll_now_cuts_the_wait_short(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply())
    rig.service.interval_seconds = 30.0
    rig.service.start()
    while not rig.coordinator.requests:
        await asyncio.sleep(0.02)
    rig.service.poll_now()
    deadline = asyncio.get_running_loop().time() + 3
    while len(rig.coordinator.requests) < 2 and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.02)
    await rig.service.stop()
    assert len(rig.coordinator.requests) >= 2


async def test_assignments_in_the_response_reach_listeners(rig: Rig) -> None:
    rig.coordinator.on("/nodes/heartbeat", heartbeat_reply(assignments=[assignment(["echo hi"])]))
    listener = Listener()
    rig.service.add_listener(listener)
    await rig.service.beat()
    assert listener.responses[0].assignments[0].command == ["echo hi"]


def test_the_interval_stays_inside_the_coordinators_offline_window(rig: Rig) -> None:
    service = rig.service
    service.apply_server_limits(45)
    assert service.interval_seconds == pytest.approx(0.1)
    service.apply_server_limits(0)
    assert service.interval_seconds == 0.1
    big = rig.make_service(5.0)
    big.apply_server_limits(6)
    assert big.interval_seconds == 2.0
    big.apply_server_limits(300)
    assert big.interval_seconds == 5.0


def test_usage_sampler_reports_bounded_real_measurements(tmp_path: Path) -> None:
    probes: list[int] = []

    def probe() -> DockerInfo:
        probes.append(1)
        return DockerInfo(available=False)

    sampler = UsageSampler(
        tmp_path / "not" / "yet", gpu_present=False, docker_probe=probe, docker_ttl=60
    )
    sampler.prime()
    first = sampler.sample()
    second = sampler.sample()
    for sample in (first, second):
        assert 0 <= sample.cpu_percent <= 100
        assert 0 < sample.ram_percent <= 100
        assert 0 <= sample.disk_percent <= 100
        assert sample.gpu_percent is None
        assert sample.docker_available is False
    assert len(probes) == 1  # the Docker probe is cached between heartbeats


def test_gpu_usage_is_only_measured_for_nodes_with_a_gpu(tmp_path: Path) -> None:
    asked: list[list[str]] = []

    def runner(args: list[str], timeout: float) -> str:
        asked.append(list(args))
        return "64\n"

    sampler = UsageSampler(
        tmp_path,
        gpu_present=False,
        gpu_runner=runner,
        docker_probe=lambda: DockerInfo(available=False),
    )
    assert sampler.sample().gpu_percent is None
    assert asked == []
    sampler.gpu_present = True  # set after registration discovers the GPU
    assert sampler.sample().gpu_percent == 64.0
    assert asked
