import httpx
import pytest
from sqlalchemy.engine import make_url
from support import OPERATOR_TOKEN, admin_sql, bearer

from nexora_coordinator.core.config import Settings
from nexora_coordinator.main import create_app

pytestmark = pytest.mark.integration


async def test_boot_openapi_and_dependency_recovery(
    settings: Settings, admin_database_url: str
) -> None:
    app = create_app(settings)
    database = make_url(settings.database_url).database
    assert database is not None
    assert database.startswith("nexora_test_")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        ready = await client.get("/health")
        assert ready.status_code == 200
        assert ready.json()["checks"] == {"postgres": "ok", "redis": "ok"}
        spec = (await client.get("/openapi.json")).json()
        assert spec["info"]["version"] == settings.api_version
        paths = {path: set(methods) for path, methods in spec["paths"].items()}
        assert paths == {
            "/nodes/register": {"post"},
            "/nodes/heartbeat": {"post"},
            "/nodes": {"get"},
            "/nodes/{id}": {"get"},
            "/tasks": {"get", "post"},
            "/tasks/{id}": {"get"},
            "/tasks/{id}/started": {"post"},
            "/tasks/{id}/result": {"post"},
            "/tasks/{id}/logs": {"post", "get"},
            "/health": {"get"},
            "/scheduler/evaluate": {"post"},
            "/scheduler/explanations/{task_id}": {"get"},
            "/scheduler/history": {"get"},
            "/scheduler/metrics": {"get"},
            "/scheduler/status": {"get"},
            "/cluster/summary": {"get"},
            "/invites": {"get", "post"},
            "/invites/{id}": {"delete"},
            "/invites/devices": {"get"},
            "/invites/presence": {"post"},
            "/invites/pending": {"get"},
            "/invites/{code}/respond": {"post"},
        }
        assert (await client.get("/docs")).status_code == 200
        await admin_sql(admin_database_url, f'ALTER DATABASE "{database}" ALLOW_CONNECTIONS false')
        try:
            await app.state.container.engine.dispose()
            offline = await client.get("/health")
            assert offline.status_code == 503
            assert offline.json()["status"] == "unavailable"
            assert offline.json()["checks"] == {"postgres": "error", "redis": "ok"}
            failure = await client.get("/tasks", headers=bearer(OPERATOR_TOKEN))
            assert (failure.status_code, failure.json()["error"]["code"]) == (
                503,
                "SERVICE_UNAVAILABLE",
            )
            live = await client.get("/health", params={"probe": "live"})
            assert live.status_code == 200
            assert "checks" not in live.json()
        finally:
            await admin_sql(
                admin_database_url, f'ALTER DATABASE "{database}" ALLOW_CONNECTIONS true'
            )
        assert (await client.get("/health")).json()["status"] == "ok"


async def test_redis_outage_allows_degraded_boot(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"}))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "degraded"
        assert response.json()["checks"] == {"postgres": "ok", "redis": "error"}
