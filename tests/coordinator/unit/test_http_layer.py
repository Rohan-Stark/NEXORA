import io
import json
from collections.abc import Iterator

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from nexora_coordinator.core.exceptions import (
    Forbidden,
    InvalidStateTransition,
    NodeNotFound,
    ValidationFailed,
)
from nexora_coordinator.core.logger import clear_log_context, configure_logging
from nexora_coordinator.app.http import install_http_layer

pytestmark = pytest.mark.unit


class Body(BaseModel):
    count: int


@pytest.fixture
def log_stream() -> Iterator[io.StringIO]:
    buffer = io.StringIO()
    configure_logging("DEBUG", "0.0.0", stream=buffer)
    yield buffer
    clear_log_context()


@pytest.fixture
def client(log_stream: io.StringIO) -> httpx.AsyncClient:
    app = FastAPI()

    @app.get("/missing")
    async def missing() -> None:
        raise NodeNotFound()

    @app.get("/conflict")
    async def conflict() -> None:
        raise InvalidStateTransition("running")

    @app.get("/forbidden")
    async def forbidden() -> None:
        raise Forbidden("not yours")

    @app.get("/invalid")
    async def invalid() -> None:
        raise ValidationFailed(field="cursor", problem="is not a valid cursor")

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("sensitive internal detail")

    @app.get("/outage")
    async def outage() -> None:
        raise ConnectionRefusedError("database down")

    @app.get("/slow")
    async def slow() -> dict[str, str]:
        return {"ok": "yes"}

    @app.post("/echo")
    async def echo(body: Body) -> Body:
        return body

    @app.post("/tasks/{task_id}/logs")
    async def logs(task_id: str, body: dict[str, object]) -> dict[str, int]:
        return {"size": len(json.dumps(body))}

    install_http_layer(
        app,
        api_version="1.2.3",
        slow_threshold_ms=60_000,
        default_body_limit=1024,
        log_batch_body_limit=4096,
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


async def test_domain_errors_use_the_standard_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/missing", headers={"X-Correlation-Id": "abc-123"})
    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "NODE_NOT_FOUND",
            "message": "Node not found",
            "correlation_id": "abc-123",
        }
    }


async def test_conflict_and_forbidden_and_validation_codes(client: httpx.AsyncClient) -> None:
    conflict = await client.get("/conflict")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert conflict.json()["error"]["details"] == [{"current_status": "running"}]
    assert (await client.get("/forbidden")).json()["error"]["code"] == "FORBIDDEN"
    invalid = await client.get("/invalid")
    assert invalid.status_code == 422
    assert invalid.json()["error"]["details"][0]["field"] == "cursor"


async def test_unhandled_errors_never_leak_details(
    client: httpx.AsyncClient, log_stream: io.StringIO
) -> None:
    response = await client.get("/boom", headers={"X-Correlation-Id": "trace-1"})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "sensitive" not in response.text
    assert response.headers["X-Correlation-Id"] == "trace-1"
    records = lines(log_stream)
    unhandled = next(r for r in records if r["event"] == "http.unhandled_error")
    assert "sensitive internal detail" in str(unhandled["exception"])
    access = next(r for r in records if r["event"] == "http.request")
    assert access["status"] == 500


async def test_dependency_outages_become_503(client: httpx.AsyncClient) -> None:
    response = await client.get("/outage")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


async def test_validation_errors_list_fields_without_echoing_input(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/echo", json={"count": "secret-value"})
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "VALIDATION_ERROR"
    assert body["details"][0]["field"] == "count"
    assert "secret-value" not in response.text


async def test_malformed_json_is_a_400(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/echo", content=b"{not json", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "MALFORMED_REQUEST"
    not_object = await client.post("/echo", json=[1, 2])
    assert not_object.status_code == 400


async def test_unknown_route_and_wrong_method_use_the_envelope(client: httpx.AsyncClient) -> None:
    assert (await client.get("/nowhere")).json()["error"]["code"] == "NOT_FOUND"
    wrong = await client.delete("/missing")
    assert wrong.status_code == 405
    assert wrong.json()["error"]["code"] == "METHOD_NOT_ALLOWED"


async def test_oversized_bodies_are_rejected_by_declared_length(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo", content=b"x" * 2000)
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


async def test_oversized_bodies_are_rejected_while_streaming(client: httpx.AsyncClient) -> None:
    async def chunks() -> object:
        for _ in range(5):
            yield b"x" * 400

    response = await client.post("/echo", content=chunks())
    assert response.status_code == 413


async def test_log_batches_have_their_own_larger_limit(client: httpx.AsyncClient) -> None:
    body = {"data": "y" * 2000}
    assert (await client.post("/tasks/t1/logs", json=body)).status_code == 200
    too_big = await client.post("/tasks/t1/logs", json={"data": "y" * 5000})
    assert too_big.status_code == 413
    assert (await client.post("/echo", json=body)).status_code == 413


async def test_request_id_is_accepted_generated_and_validated(client: httpx.AsyncClient) -> None:
    echoed = await client.get("/slow", headers={"X-Correlation-Id": "my.id-1"})
    assert echoed.headers["X-Correlation-Id"] == "my.id-1"
    generated = await client.get("/slow")
    assert len(generated.headers["X-Correlation-Id"]) == 36
    replaced = await client.get("/slow", headers={"X-Correlation-Id": "bad id with spaces!"})
    assert replaced.headers["X-Correlation-Id"] != "bad id with spaces!"
    assert replaced.headers["X-Nexora-API-Version"] == "1.2.3"


async def test_every_request_is_logged_with_id_status_and_timing(
    client: httpx.AsyncClient, log_stream: io.StringIO
) -> None:
    response = await client.get("/slow", headers={"X-Correlation-Id": "log-me"})
    assert float(response.headers["X-Process-Time-Ms"]) >= 0
    record = next(r for r in lines(log_stream) if r["event"] == "http.request")
    assert record["request_id"] == "log-me"
    assert record["correlation_id"] == "log-me"
    assert record["method"] == "GET"
    assert record["path"] == "/slow"
    assert record["status"] == 200
    assert isinstance(record["processing_time_ms"], float)


async def test_slow_requests_are_flagged(log_stream: io.StringIO) -> None:
    app = FastAPI()

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {}

    install_http_layer(
        app,
        api_version="1",
        slow_threshold_ms=0,
        default_body_limit=1024,
        log_batch_body_limit=1024,
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        await c.get("/ping")
    assert any(r["event"] == "http.slow_request" for r in lines(log_stream))
