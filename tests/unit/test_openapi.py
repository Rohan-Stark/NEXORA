import httpx
import pytest
from support import OPERATOR_TOKEN, ManualClock, bearer, make_settings

from nexora_coordinator.main import build_container, create_app

pytestmark = pytest.mark.unit


def test_openapi_contract_without_application_startup() -> None:
    settings = make_settings(
        "postgresql+asyncpg://offline.invalid/nexora", "redis://offline.invalid", "test:"
    )
    schema = create_app(settings).openapi()
    operations = {
        (method.upper(), path): operation
        for path, methods in schema["paths"].items()
        for method, operation in methods.items()
    }
    assert set(operations) == {
        ("POST", "/nodes/register"),
        ("POST", "/nodes/heartbeat"),
        ("GET", "/nodes"),
        ("GET", "/nodes/{id}"),
        ("POST", "/tasks"),
        ("GET", "/tasks"),
        ("GET", "/tasks/{id}"),
        ("POST", "/tasks/{id}/started"),
        ("POST", "/tasks/{id}/result"),
        ("GET", "/tasks/{id}/logs"),
        ("POST", "/tasks/{id}/logs"),
        ("GET", "/health"),
        ("POST", "/scheduler/evaluate"),
        ("GET", "/scheduler/explanations/{task_id}"),
        ("GET", "/scheduler/history"),
        ("GET", "/scheduler/metrics"),
        ("GET", "/scheduler/status"),
        ("GET", "/cluster/summary"),
        ("POST", "/invites"),
        ("GET", "/invites"),
        ("DELETE", "/invites/{id}"),
        ("GET", "/invites/devices"),
        ("POST", "/invites/presence"),
        ("GET", "/invites/pending"),
        ("POST", "/invites/{code}/respond"),
    }
    public_operations = {
        ("GET", "/health"),
        ("POST", "/invites/presence"),
        ("GET", "/invites/pending"),
        ("POST", "/invites/{code}/respond"),
    }
    assert schema["info"]["version"] == settings.api_version
    for key, operation in operations.items():
        assert bool(operation.get("security")) == (key not in public_operations)


async def test_live_auth_and_validation_need_no_backing_services() -> None:
    settings = make_settings(
        "postgresql+asyncpg://offline.invalid/nexora", "redis://offline.invalid", "test:"
    )
    clock = ManualClock()
    app = create_app(settings, clock)
    services = build_container(settings, clock)
    app.state.container = services
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://in-process"
        ) as client:
            live = await client.get(
                "/health", params={"probe": "live"}, headers={"X-Correlation-Id": "offline-probe"}
            )
            assert live.json()["status"] == "ok"
            assert "checks" not in live.json()
            assert live.headers["X-Correlation-Id"] == "offline-probe"
            assert float(live.headers["X-Process-Time-Ms"]) >= 0
            assert live.headers["X-Content-Type-Options"] == "nosniff"
            assert live.headers["X-Frame-Options"] == "DENY"
            assert live.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
            assert "camera=()" in live.headers["Permissions-Policy"]
            assert (await client.get("/nodes")).json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
            bad = await client.post(
                "/tasks",
                headers=bearer(OPERATOR_TOKEN),
                json={"name": "job", "image": "alpine", "required_resources": []},
            )
            assert bad.status_code == 422
            assert bad.json()["error"]["details"][0]["field"] == "required_resources"
            wrong_kind = await client.post(
                "/nodes/heartbeat", json={}, headers=bearer(OPERATOR_TOKEN)
            )
            assert wrong_kind.status_code == 401
            assert wrong_kind.json()["error"]["code"] == "INVALID_TOKEN"
            root_json = await client.get("/", headers={"Accept": "application/json"})
            assert root_json.status_code == 200
            assert root_json.json()["service"] == "nexora-coordinator"
            root_html = await client.get("/", headers={"Accept": "text/html"})
            assert root_html.status_code == 200
            assert "Nexora Coordinator" in root_html.text
    finally:
        await services.redis.aclose()
        await services.engine.dispose()
