import json
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ValidationError
from support import register_payload, task_payload

from nexora_coordinator.schemas.common import UtcDatetime
from nexora_coordinator.schemas.logs import LogBatchRequest
from nexora_coordinator.schemas.nodes import HeartbeatRequest, NodeRegisterRequest
from nexora_coordinator.schemas.tasks import TaskCreateRequest, TaskResultRequest

pytestmark = pytest.mark.unit

NODE_ID = "5b0c7d9e-1111-4222-8333-444455556666"


def fields_with_errors(error: ValidationError) -> set[str]:
    return {".".join(str(part) for part in item["loc"]) for item in error.errors()}


def test_valid_registration_normalises_the_ip_address() -> None:
    request = NodeRegisterRequest.model_validate(register_payload(ip_address="::1"))
    assert request.ip_address == "::1"


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"machine_id": "short"}, "machine_id"),
        ({"machine_id": "has space in it"}, "machine_id"),
        ({"hostname": "bad host!"}, "hostname"),
        ({"hostname": ""}, "hostname"),
        ({"ip_address": "999.1.1.1"}, "ip_address"),
        ({"os_type": "beos"}, "os_type"),
        ({"arch": "mips"}, "arch"),
        ({"cpu_cores": 0}, "cpu_cores"),
        ({"cpu_cores": 4097}, "cpu_cores"),
        ({"cpu_cores": "8"}, "cpu_cores"),
        ({"ram_total_mib": 63}, "ram_total_mib"),
        ({"gpu_present": "yes"}, "gpu_present"),
        ({"agent_version": ""}, "agent_version"),
        ({"os_version": "x" * 129}, "os_version"),
    ],
)
def test_registration_rejects_invalid_fields(override: dict[str, object], field: str) -> None:
    with pytest.raises(ValidationError) as raised:
        NodeRegisterRequest.model_validate(register_payload(**override))
    assert field in fields_with_errors(raised.value)


@pytest.mark.parametrize(
    "override",
    [
        {"gpu_present": True, "gpu_model": None},
        {"gpu_present": False, "gpu_model": "RTX 4090"},
    ],
)
def test_registration_requires_gpu_model_exactly_when_gpu_is_present(
    override: dict[str, object],
) -> None:
    with pytest.raises(ValidationError, match="gpu_model"):
        NodeRegisterRequest.model_validate(register_payload(**override))


def test_registration_accepts_gpu_with_model() -> None:
    request = NodeRegisterRequest.model_validate(
        register_payload(gpu_present=True, gpu_model="RTX 4090")
    )
    assert request.gpu_model == "RTX 4090"


def test_registration_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError) as raised:
        NodeRegisterRequest.model_validate(register_payload(extra_field=1))
    assert "extra_field" in fields_with_errors(raised.value)


def heartbeat(**override: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "node_id": NODE_ID,
        "session_id": NODE_ID,
        "sequence": 0,
        "cpu_usage_percent": 10,
        "ram_usage_percent": 20.5,
        "disk_usage_percent": 30,
        "docker_available": True,
        "active_tasks": [],
    }
    payload.update(override)
    return payload


@pytest.mark.parametrize(
    "override",
    [
        {"cpu_usage_percent": -1},
        {"cpu_usage_percent": 100.1},
        {"ram_usage_percent": "50"},
        {"disk_usage_percent": True},
        {"gpu_usage_percent": 101},
        {"sequence": -1},
        {"sequence": 1.5},
        {"node_id": "not-a-uuid"},
        {"active_tasks": [{"task_id": NODE_ID, "attempt": 0}]},
    ],
)
def test_heartbeat_rejects_out_of_range_values(override: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        HeartbeatRequest.model_validate(heartbeat(**override))


def test_heartbeat_rejects_nan_and_accepts_boundaries() -> None:
    with pytest.raises(ValidationError):
        HeartbeatRequest.model_validate(heartbeat(cpu_usage_percent=float("nan")))
    ok = HeartbeatRequest.model_validate(heartbeat(cpu_usage_percent=0, ram_usage_percent=100))
    assert ok.ram_usage_percent == 100


def test_heartbeat_limits_active_tasks() -> None:
    tasks = [{"task_id": NODE_ID, "attempt": 1}] * 1001
    with pytest.raises(ValidationError):
        HeartbeatRequest.model_validate(heartbeat(active_tasks=tasks))


def test_task_defaults_match_the_contract() -> None:
    request = TaskCreateRequest.model_validate({"name": "t", "image": "alpine"})
    assert request.required_resources.cpu_cores == 1.0
    assert request.required_resources.memory_mib == 512
    assert request.required_resources.gpu is False
    assert request.timeout_seconds == 3600
    assert request.max_attempts == 1
    assert request.task_type.value == "container"
    assert request.environment == {}


@pytest.mark.parametrize(
    "image",
    [
        "alpine",
        "python:3.12-alpine",
        "library/python:3.12",
        "ghcr.io/org/app:v1",
        "registry.local:5000/team/app:latest",
        "alpine@sha256:" + "a" * 64,
        "python:3.12@sha256:" + "b" * 64,
    ],
)
def test_valid_image_references(image: str) -> None:
    assert TaskCreateRequest.model_validate({"name": "t", "image": image}).image == image


@pytest.mark.parametrize(
    "image",
    [
        "",
        "Alpine",
        "has space",
        "UPPER/case",
        "alpine@sha256:abc",
        "-bad",
        "a//b",
        "alpine:",
        "a b:1",
    ],
)
def test_invalid_image_references(image: str) -> None:
    with pytest.raises(ValidationError):
        TaskCreateRequest.model_validate({"name": "t", "image": image})


@pytest.mark.parametrize(
    "override",
    [
        {"name": ""},
        {"name": "bad\nname"},
        {"name": "x" * 129},
        {"command": []},
        {"command": [""]},
        {"command": ["x"] * 65},
        {"environment": {"1BAD": "v"}},
        {"environment": {"NEXORA_TOKEN": "v"}},
        {"environment": {"OK": "x" * 4097}},
        {"environment": {f"K{i}": "v" for i in range(65)}},
        {"required_resources": {"cpu_cores": 0}},
        {"required_resources": {"cpu_cores": -1}},
        {"required_resources": {"cpu_cores": 1.234}},
        {"required_resources": {"cpu_cores": "1"}},
        {"required_resources": {"cpu_cores": 5000}},
        {"required_resources": {"memory_mib": 8}},
        {"required_resources": {"gpu_model": "RTX"}},
        {"required_resources": {"os_type": "beos"}},
        {"timeout_seconds": 0},
        {"timeout_seconds": 86401},
        {"max_attempts": 6},
        {"task_type": "vm"},
        {"surprise": True},
    ],
)
def test_invalid_task_requests(override: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TaskCreateRequest.model_validate(task_payload(**override))


def test_gpu_task_with_model_and_os_is_valid() -> None:
    request = TaskCreateRequest.model_validate(
        task_payload(
            required_resources={"gpu": True, "gpu_model": "RTX 4090", "os_type": "windows"}
        )
    )
    assert request.required_resources.gpu_model == "RTX 4090"


def test_multibyte_command_items_are_limited_by_bytes() -> None:
    with pytest.raises(ValidationError):
        TaskCreateRequest.model_validate(task_payload(command=["é" * 2049]))


@pytest.mark.parametrize(
    ("body", "valid"),
    [
        (
            {"attempt": 1, "termination_reason": "exited", "exit_code": 0, "duration_seconds": 1},
            True,
        ),
        ({"attempt": 1, "termination_reason": "exited", "duration_seconds": 1}, False),
        ({"attempt": 1, "termination_reason": "lost", "duration_seconds": 1}, False),
        ({"attempt": 1, "termination_reason": "oom_killed", "duration_seconds": 2}, True),
        ({"attempt": 1, "termination_reason": "timeout"}, False),
        ({"attempt": 1, "termination_reason": "image_pull_failed"}, True),
        ({"attempt": 1, "termination_reason": "start_failed", "error_message": "x"}, True),
        (
            {"attempt": 1, "termination_reason": "exited", "exit_code": 0, "duration_seconds": -1},
            False,
        ),
        ({"attempt": 0, "termination_reason": "image_pull_failed"}, False),
        (
            {"attempt": 1, "termination_reason": "image_pull_failed", "error_message": "é" * 1100},
            False,
        ),
    ],
)
def test_result_request_rules(body: dict[str, object], valid: bool) -> None:
    if valid:
        TaskResultRequest.model_validate(body)
    else:
        with pytest.raises(ValidationError):
            TaskResultRequest.model_validate(body)


def log_batch(**override: object) -> dict[str, object]:
    entry = {
        "seq": 0,
        "level": "info",
        "stream": "stdout",
        "message": "hello",
        "timestamp": "2026-11-27T10:00:00.000Z",
    }
    entry.update(override)  # type: ignore[arg-type]
    return {"attempt": 1, "entries": [entry]}


def test_valid_log_batch() -> None:
    batch = LogBatchRequest.model_validate(log_batch())
    assert batch.entries[0].timestamp.tzinfo is not None


@pytest.mark.parametrize(
    "override",
    [
        {"level": "fatal"},
        {"stream": "stdin"},
        {"seq": -1},
        {"timestamp": "2026-11-27T10:00:00"},
        {"message": "x" * 65_537},
    ],
)
def test_invalid_log_entries(override: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LogBatchRequest.model_validate(log_batch(**override))


def test_log_batch_size_limits() -> None:
    entries = log_batch()["entries"]
    with pytest.raises(ValidationError):
        LogBatchRequest.model_validate({"attempt": 1, "entries": []})
    with pytest.raises(ValidationError):
        LogBatchRequest.model_validate({"attempt": 1, "entries": entries * 501})
    with pytest.raises(ValidationError):
        LogBatchRequest.model_validate({"attempt": 0, "entries": entries})


def test_timestamps_serialise_as_utc_with_milliseconds_and_z() -> None:
    class Holder(BaseModel):
        at: UtcDatetime

    value = datetime(2026, 11, 27, 10, 0, 0, 123456, tzinfo=UTC)
    assert json.loads(Holder(at=value).model_dump_json())["at"] == "2026-11-27T10:00:00.123Z"
