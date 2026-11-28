"""The agent declares its own wire models (DM-0023); these tests pin them to the coordinator's schemas."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from agent_support import assignment, heartbeat_reply, register_reply

from nexora_agent.communication import models as agent
from nexora_agent.execution.failures import FailureCategory as AgentCategory
from nexora_agent.execution.result import ContainerMetadata
from nexora_agent.execution.result import TerminationReason as AgentTermination
from nexora_agent.logging import LogLevel as AgentLevel
from nexora_agent.logging import LogStream as AgentStream
from nexora_coordinator.domain import enums as coordinator_enums
from nexora_coordinator.schemas import logs as coordinator_logs
from nexora_coordinator.schemas import nodes as coordinator_nodes
from nexora_coordinator.schemas import tasks as coordinator_tasks

pytestmark = pytest.mark.unit


def test_registration_request_is_accepted_by_the_coordinator() -> None:
    payload = agent.RegistrationRequest(
        machine_id="11111111-2222-3333-4444-555555555555",
        hostname="gpu-box.local",
        ip_address="100.64.0.7",
        os_type="windows",
        os_version="Windows-11-10.0.26100-SP0",
        arch="x86_64",
        cpu_cores=16,
        ram_total_mib=65536,
        gpu_present=True,
        gpu_model="NVIDIA GeForce RTX 4090",
        docker_available=True,
        agent_version="0.1.0.dev0",
    ).model_dump(mode="json")
    parsed = coordinator_nodes.NodeRegisterRequest.model_validate(payload)
    assert parsed.gpu_model == "NVIDIA GeForce RTX 4090"
    assert set(payload) == set(coordinator_nodes.NodeRegisterRequest.model_fields)


def test_heartbeat_request_is_accepted_by_the_coordinator() -> None:
    payload = agent.HeartbeatRequest(
        node_id=uuid4(),
        session_id=uuid4(),
        sequence=12,
        cpu_usage_percent=12.5,
        ram_usage_percent=40.0,
        gpu_usage_percent=None,
        disk_usage_percent=55.5,
        docker_available=True,
        active_tasks=[agent.ActiveTaskRef(task_id=uuid4(), attempt=2)],
    ).model_dump(mode="json")
    parsed = coordinator_nodes.HeartbeatRequest.model_validate(payload)
    assert parsed.active_tasks[0].attempt == 2
    assert set(payload) == set(coordinator_nodes.HeartbeatRequest.model_fields)


def test_log_batch_is_accepted_by_the_coordinator() -> None:
    payload = agent.LogBatchRequest(
        attempt=1,
        entries=[
            agent.LogEntryWire(
                seq=7,
                level=AgentLevel.WARNING,
                stream=AgentStream.STDERR,
                message="héllo",
                timestamp=datetime.now(UTC),
            )
        ],
    ).model_dump(mode="json")
    parsed = coordinator_logs.LogBatchRequest.model_validate(payload)
    assert parsed.entries[0].seq == 7
    assert parsed.entries[0].stream.value == "stderr"


def test_started_request_is_accepted_by_the_coordinator() -> None:
    payload = agent.StartedRequest(attempt=1, container_id="local:4242").model_dump(mode="json")
    assert coordinator_tasks.TaskStartedRequest.model_validate(payload).container_id == "local:4242"


@pytest.mark.parametrize(
    "request_",
    [
        agent.ResultRequest(
            attempt=1,
            termination_reason=AgentTermination.EXITED,
            exit_code=0,
            duration_seconds=1.234,
        ),
        agent.ResultRequest(
            attempt=2,
            termination_reason=AgentTermination.EXITED,
            exit_code=-1073741819,
            duration_seconds=0.1,
        ),
        agent.ResultRequest(
            attempt=1,
            termination_reason=AgentTermination.TIMEOUT,
            duration_seconds=30.0,
            error_message="task exceeded its timeout of 30 seconds",
        ),
        agent.ResultRequest(
            attempt=1,
            termination_reason=AgentTermination.START_FAILED,
            error_message="command not found: x",
        ),
    ],
    ids=["exited", "signed-crash-code", "timeout", "start-failed"],
)
def test_every_result_shape_satisfies_the_coordinators_consistency_rules(
    request_: agent.ResultRequest,
) -> None:
    coordinator_tasks.TaskResultRequest.model_validate(request_.to_payload())


def test_registration_response_from_the_coordinator_parses() -> None:
    reply = register_reply()
    parsed = agent.RegistrationResponse.model_validate(reply.body)
    assert parsed.node.id
    assert parsed.node_token.get_secret_value().startswith("dmn_")
    assert parsed.config.log_batch_max_entries == 500


def test_registration_config_fields_match_the_coordinator() -> None:
    assert set(agent.AgentConfig.model_fields) == set(coordinator_nodes.AgentConfig.model_fields)


def test_heartbeat_response_with_work_parses() -> None:
    work = assignment(["python", "-c", "print(1)"])
    stop = {"task_id": str(uuid4()), "attempt": 3, "reason": "stale_attempt"}
    reply = heartbeat_reply(assignments=[work], stops=[stop])
    parsed = agent.HeartbeatResponse.model_validate(reply.body)
    assert parsed.assignments[0].command == ["python", "-c", "print(1)"]
    assert parsed.assignments[0].required_resources.memory_mib == 256
    assert parsed.assignments[0].environment == {}
    assert parsed.stop_tasks[0].attempt == 3


def test_assignment_without_a_command_parses_so_it_can_be_rejected_explicitly() -> None:
    parsed = agent.HeartbeatResponse.model_validate(
        heartbeat_reply(assignments=[assignment(None)]).body
    )
    assert parsed.assignments[0].command is None


def test_log_response_parses() -> None:
    body = coordinator_logs.LogBatchResponse(
        accepted=3, duplicates=1, dropped=0, truncated=False
    ).model_dump(mode="json")
    assert agent.LogBatchResult.model_validate(body).duplicates == 1


def test_unknown_response_fields_are_ignored_but_unknown_request_fields_are_refused() -> None:
    reply = heartbeat_reply()
    assert reply.body is not None
    parsed = agent.HeartbeatResponse.model_validate({**reply.body, "future_field": 1})
    assert parsed.node_status == "online"
    with pytest.raises(ValueError, match=r"(?i)extra"):
        agent.StartedRequest.model_validate({"attempt": 1, "container_id": "x", "extra": 1})


def test_enumerations_match_the_coordinator() -> None:
    assert {v.value for v in AgentLevel} == {v.value for v in coordinator_enums.LogLevel}
    assert {v.value for v in AgentStream} == {v.value for v in coordinator_enums.LogStream}
    reportable = {v.value for v in coordinator_enums.TerminationReason} - {"lost"}
    assert {v.value for v in AgentTermination} == reportable


def test_container_results_with_metadata_are_accepted_by_the_coordinator() -> None:
    container = ContainerMetadata(
        container_id="c" * 64,
        image="python:3.12",
        image_id="sha256:" + "a" * 64,
        oom_killed=True,
        pull_seconds=1.5,
        start_seconds=0.3,
        peak_memory_mib=63.9,
        limits={
            "cpu_cores": 1.0,
            "memory_mib": 64,
            "network": "none",
            "read_only": True,
            "user": None,
        },
        lifecycle=[
            {"state": "created", "at": "2026-01-01T00:00:00+00:00"},
            {"state": "failed", "at": "2026-01-01T00:00:01+00:00", "detail": "x"},
        ],
    )
    request_ = agent.ResultRequest(
        attempt=1,
        termination_reason=AgentTermination.OOM_KILLED,
        exit_code=137,
        duration_seconds=2.0,
        error_message="the container ran out of memory",
        failure_category="oom",
        retryable=False,
        recovery="raise memory_mib",
        output_bytes=10,
        container=container,
    )

    parsed = coordinator_tasks.TaskResultRequest.model_validate(request_.to_payload())

    assert parsed.failure_category is coordinator_enums.FailureCategory.OOM
    assert parsed.container is not None and parsed.container.oom_killed


def test_a_pull_failure_with_failure_details_satisfies_the_coordinator() -> None:
    request_ = agent.ResultRequest(
        attempt=1,
        termination_reason=AgentTermination.IMAGE_PULL_FAILED,
        error_message="manifest unknown",
        failure_category="image_pull",
        retryable=False,
    )
    coordinator_tasks.TaskResultRequest.model_validate(request_.to_payload())


def test_the_container_metadata_fields_and_failure_categories_match_the_coordinator() -> None:
    assert set(ContainerMetadata.model_fields) == set(
        coordinator_tasks.ContainerReport.model_fields
    )
    assert {v.value for v in AgentCategory} == {v.value for v in coordinator_enums.FailureCategory}
