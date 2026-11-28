import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from agent_support import (
    JOIN_TOKEN,
    NODE_TOKEN,
    Reply,
    ScriptedCoordinator,
    error_body,
    quick_collector,
    register_reply,
    scripted_coordinator,
    unused_port,
)
from pydantic import SecretStr
from structlog.testing import capture_logs

from nexora_agent.app.identity import NodeIdentity
from nexora_agent.app.metrics import RuntimeMetrics
from nexora_agent.app.retry import RetryPolicy
from nexora_agent.collectors.gpu import GpuInfo, GpuStatus
from nexora_agent.collectors.snapshot import NodeHardwareSnapshot
from nexora_agent.communication import ApiClient
from nexora_agent.communication.models import RegistrationResponse
from nexora_agent.exceptions import RegistrationFailure
from nexora_agent.services.registration import NodeRegistrationService, build_registration_request
from nexora_agent.state.local_store import LocalStore, StoredNode
from nexora_agent.state.node_state import NodeRuntimeState, NodeStateMachine

pytestmark = pytest.mark.unit

S = NodeRuntimeState
DOWN = Reply(503, error_body("dependency_unavailable", "later"))
FAST = RetryPolicy(None, base_delay=0.01, max_delay=0.02, jitter=0.0)


class Rig:
    def __init__(self, coordinator: ScriptedCoordinator, api: ApiClient, tmp_path: Path) -> None:
        self.coordinator = coordinator
        self.api = api
        self.store = LocalStore(tmp_path)
        self.store.load()
        self.state = NodeStateMachine()
        self.metrics = RuntimeMetrics()
        self.identity = NodeIdentity(node_name="reg-test-node", tags=["gpu"])
        self.registered: list[tuple[RegistrationResponse, NodeHardwareSnapshot]] = []
        self.tmp_path = tmp_path

    def service(self, policy: RetryPolicy = FAST) -> NodeRegistrationService:
        return NodeRegistrationService(
            self.api,
            quick_collector(self.tmp_path),
            self.identity,
            self.store,
            self.state,
            self.metrics,
            policy,
            self.coordinator.url,
            on_registered=lambda response, snapshot: self.registered.append((response, snapshot)),
        )


@pytest_asyncio.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    with scripted_coordinator() as coordinator:
        api = ApiClient(coordinator.url, SecretStr(JOIN_TOKEN), connect_timeout=1.0, timeout=1.0)
        yield Rig(coordinator, api, tmp_path)
        await api.aclose()


async def test_registration_discovers_registers_persists_and_goes_online(rig: Rig) -> None:
    node_id = uuid4()
    rig.coordinator.on("/nodes/register", register_reply(node_id, token="dmn_" + "q" * 40))
    response = await rig.service().register()

    assert response.node.id == node_id
    assert rig.state.state is S.ONLINE
    assert [(c.source, c.target) for c in rig.state.history] == [
        (S.INITIALIZING, S.REGISTERING),
        (S.REGISTERING, S.ONLINE),
    ]
    assert rig.identity.node_id == node_id
    assert rig.api.has_node_token
    assert rig.metrics.registration_count == 1
    assert len(rig.registered) == 1
    assert rig.registered[0][0].config.offline_after_seconds == 45

    (request,) = rig.coordinator.requests_to("/nodes/register")
    body = request.body
    assert body["hostname"] == "reg-test-node"
    assert UUID(body["machine_id"])
    assert body["cpu_cores"] >= 1
    assert body["ram_total_mib"] >= 64
    assert body["gpu_present"] is False
    assert body["gpu_model"] is None
    assert body["os_type"] in ("windows", "linux", "macos")
    assert request.headers["Authorization"] == f"Bearer {JOIN_TOKEN}"

    saved = LocalStore(rig.tmp_path).load()
    assert saved.node is not None
    assert saved.node.node_id == node_id
    assert saved.last_registration_at is not None
    assert saved.node.coordinator_url == rig.coordinator.url
    assert "dmn_" not in (rig.tmp_path / "state.json").read_text(encoding="utf-8")


async def test_registration_survives_coordinator_outages_and_reports_each_phase(rig: Rig) -> None:
    rig.coordinator.on("/nodes/register", DOWN, DOWN, register_reply())
    await rig.service().register()
    assert rig.state.state is S.ONLINE
    assert rig.metrics.retry_count == 2
    assert rig.metrics.registration_count == 1
    path = [c.target for c in rig.state.history]
    assert path == [S.REGISTERING, S.OFFLINE, S.REGISTERING, S.OFFLINE, S.REGISTERING, S.ONLINE]
    assert len(rig.coordinator.requests_to("/nodes/register")) == 3


async def test_registration_retries_while_the_coordinator_is_not_even_listening(
    tmp_path: Path,
) -> None:
    api = ApiClient(f"http://127.0.0.1:{unused_port()}", SecretStr(JOIN_TOKEN), connect_timeout=0.3)
    service = NodeRegistrationService(
        api,
        quick_collector(tmp_path),
        NodeIdentity(node_name="n"),
        LocalStore(tmp_path),
        NodeStateMachine(),
        RuntimeMetrics(),
        RetryPolicy(2, base_delay=0.01, max_delay=0.02, jitter=0.0),
        "http://127.0.0.1:1",
    )
    try:
        with pytest.raises(RegistrationFailure) as caught:
            await service.register()
        assert caught.value.retryable
        assert caught.value.context["cause"] == "coordinator_unavailable"
    finally:
        await api.aclose()


async def test_exhausted_attempts_leave_the_node_offline_and_retryable(rig: Rig) -> None:
    rig.coordinator.on("/nodes/register", DOWN)
    with pytest.raises(RegistrationFailure) as caught:
        await rig.service(RetryPolicy(3, 0.01, 0.02, jitter=0.0)).register()
    assert caught.value.retryable
    assert rig.state.state is S.OFFLINE
    assert rig.metrics.registration_count == 0
    assert len(rig.coordinator.requests_to("/nodes/register")) == 3


async def test_a_rejected_join_token_is_fatal_and_moves_to_error(rig: Rig) -> None:
    rig.coordinator.on("/nodes/register", Reply(401, error_body("invalid_token", "bad join token")))
    with pytest.raises(RegistrationFailure) as caught:
        await rig.service().register()
    assert caught.value.code == "join_token_rejected"
    assert not caught.value.retryable
    assert rig.state.state is S.ERROR
    assert len(rig.coordinator.requests_to("/nodes/register")) == 1
    assert not rig.api.has_node_token


async def test_a_rejected_payload_is_fatal_and_carries_the_status(rig: Rig) -> None:
    rig.coordinator.on("/nodes/register", Reply(422, error_body("validation_failed", "hostname")))
    with pytest.raises(RegistrationFailure) as caught:
        await rig.service().register()
    assert caught.value.context["status_code"] == 422
    assert rig.state.state is S.ERROR


async def test_shutdown_during_the_backoff_aborts_registration_cleanly(rig: Rig) -> None:
    rig.coordinator.on("/nodes/register", DOWN)
    stop = asyncio.Event()
    slow = RetryPolicy(None, base_delay=30.0, max_delay=30.0, jitter=0.0)
    task = asyncio.create_task(rig.service(slow).register(stop))
    while not rig.coordinator.requests_to("/nodes/register"):
        await asyncio.sleep(0.02)
    stop.set()
    with pytest.raises(RegistrationFailure) as caught:
        await asyncio.wait_for(task, 5)
    assert "shutdown" in caught.value.message
    assert not caught.value.retryable
    assert rig.state.state is S.OFFLINE


async def test_reregistration_rediscovers_and_rotates_the_token(rig: Rig) -> None:
    node_id = uuid4()
    rig.coordinator.on(
        "/nodes/register",
        register_reply(node_id, token="dmn_" + "1" * 40),
        register_reply(node_id, token="dmn_" + "2" * 40),
    )
    service = rig.service()
    await service.register()
    first = service.snapshot
    await service.register()
    assert service.snapshot is not first
    assert rig.metrics.registration_count == 2
    assert [c.target for c in rig.state.history] == [
        S.REGISTERING,
        S.ONLINE,
        S.REGISTERING,
        S.ONLINE,
    ]
    assert rig.state.state is S.ONLINE


async def test_startup_can_reuse_the_discovery_it_already_did(rig: Rig) -> None:
    rig.coordinator.on("/nodes/register", register_reply())
    service = rig.service()
    snapshot = await service.discover()
    await service.register(refresh=False)
    assert service.snapshot is snapshot


async def test_a_changed_node_identity_is_logged(rig: Rig) -> None:
    rig.store.state.node = StoredNode(
        node_id=uuid4(),
        node_name="old",
        coordinator_url="http://old",
        registered_at=datetime.now(UTC),
    )
    rig.coordinator.on("/nodes/register", register_reply())
    with capture_logs() as logs:
        await rig.service().register()
    assert "registration.node_id_changed" in [entry["event"] for entry in logs]


async def test_registration_payload_reflects_a_usable_gpu(tmp_path: Path) -> None:
    snapshot = quick_collector(tmp_path).collect()
    with_gpu = snapshot.model_copy(
        update={
            "gpu": GpuInfo(status=GpuStatus.PRESENT, model="NVIDIA L4", vendor="NVIDIA", count=1)
        }
    )
    request = build_registration_request(with_gpu, "gpu-node")
    assert (request.gpu_present, request.gpu_model, request.hostname) == (
        True,
        "NVIDIA L4",
        "gpu-node",
    )
    unsupported = snapshot.model_copy(
        update={
            "gpu": GpuInfo(status=GpuStatus.UNSUPPORTED, other_adapters=["AMD Radeon"], detail="x")
        }
    )
    request = build_registration_request(unsupported, "n")
    assert (request.gpu_present, request.gpu_model) == (False, None)


async def test_payload_is_always_valid_for_the_coordinators_limits(tmp_path: Path) -> None:
    snapshot = quick_collector(tmp_path).collect()
    tiny = snapshot.model_copy(
        update={"memory": snapshot.memory.model_copy(update={"total_mib": 1})}
    )
    assert build_registration_request(tiny, "n").ram_total_mib == 64
    payload = json.loads(build_registration_request(snapshot, "n").model_dump_json())
    assert "token" not in " ".join(payload)
    assert NODE_TOKEN not in json.dumps(payload)
