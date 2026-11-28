import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import sqlalchemy as sa
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine

from nexora_coordinator.core.config import Settings
from nexora_coordinator.dependencies.container import Container
from nexora_coordinator.domain.placement import PlacementDecision

JOIN_TOKEN = "dmj_" + "j" * 40
OPERATOR_TOKEN = "dmo_" + "o" * 40
SECRET_KEY = "k" * 48
COORDINATOR_DIR = Path(__file__).resolve().parents[1] / "coordinator"


def run_alembic(database_url: str, *args: str) -> None:
    """Run the real Alembic CLI against a database."""
    env = {**os.environ, "NEXORA_DATABASE_URL": database_url}
    subprocess.run(  # noqa: S603 - arguments are fixed by the migration tests
        [sys.executable, "-m", "alembic", *args],
        cwd=COORDINATOR_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


async def admin_sql(admin_url: str, statement: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(sa.text(statement))
    finally:
        await engine.dispose()


class ManualClock:
    """A controllable clock for the system under test; real services still run on real time."""

    def __init__(self) -> None:
        self._now = datetime.now(UTC)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


def make_settings(database_url: str, redis_url: str, key_prefix: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_env": "test",
        "log_level": "WARNING",
        "database_url": database_url,
        "redis_url": redis_url,
        "redis_key_prefix": key_prefix,
        "secret_key": SECRET_KEY,
        "auth_join_token": JOIN_TOKEN,
        "auth_operator_token": OPERATOR_TOKEN,
        "liveness_sweeper_enabled": False,
        "scheduler_require_container_runtime": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register_payload(machine_id: str = "machine-0001", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "machine_id": machine_id,
        "hostname": "worker-1",
        "ip_address": "100.64.0.10",
        "os_type": "linux",
        "os_version": "Ubuntu 24.04",
        "arch": "x86_64",
        "cpu_cores": 8,
        "ram_total_mib": 16384,
        "gpu_present": False,
        "gpu_model": None,
        "docker_available": True,
        "agent_version": "0.1.0",
    }
    payload.update(overrides)
    return payload


def task_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": "count-primes",
        "image": "python:3.12-alpine",
        "command": ["python", "-c", "print('hello')"],
        "required_resources": {"cpu_cores": 1.0, "memory_mib": 256},
        "timeout_seconds": 60,
    }
    payload.update(overrides)
    return payload


@dataclass(frozen=True)
class RegisteredNode:
    id: UUID
    token: str
    body: dict[str, Any]

    @property
    def headers(self) -> dict[str, str]:
        return bearer(self.token)


@dataclass
class Stack:
    """A running coordinator app, its HTTP client and its container."""

    app: FastAPI
    client: httpx.AsyncClient
    container: Container
    clock: ManualClock
    settings: Settings

    @property
    def operator(self) -> dict[str, str]:
        return bearer(OPERATOR_TOKEN)

    async def register(self, machine_id: str = "machine-0001", **overrides: Any) -> RegisteredNode:
        response = await self.client.post(
            "/nodes/register",
            json=register_payload(machine_id, **overrides),
            headers=bearer(JOIN_TOKEN),
        )
        assert response.status_code in (200, 201), response.text
        body = response.json()
        return RegisteredNode(UUID(body["node"]["id"]), body["node_token"], body)

    async def heartbeat(
        self,
        node: RegisteredNode,
        *,
        sequence: int = 0,
        session_id: UUID | None = None,
        active_tasks: list[dict[str, Any]] | None = None,
        **overrides: Any,
    ) -> httpx.Response:
        payload: dict[str, Any] = {
            "node_id": str(node.id),
            "session_id": str(session_id or self._default_session(node)),
            "sequence": sequence,
            "cpu_usage_percent": 12.5,
            "ram_usage_percent": 40.0,
            "gpu_usage_percent": None,
            "disk_usage_percent": 55.5,
            "docker_available": True,
            "active_tasks": active_tasks or [],
        }
        payload.update(overrides)
        return await self.client.post("/nodes/heartbeat", json=payload, headers=node.headers)

    _sessions: dict[UUID, UUID] | None = None

    def _default_session(self, node: RegisteredNode) -> UUID:
        if self._sessions is None:
            self._sessions = {}
        return self._sessions.setdefault(node.id, uuid4())

    async def submit(self, key: str | None = None, **overrides: Any) -> httpx.Response:
        headers = dict(self.operator)
        if key:
            headers["Idempotency-Key"] = key
        return await self.client.post("/tasks", json=task_payload(**overrides), headers=headers)

    async def submit_ok(self, **overrides: Any) -> UUID:
        response = await self.submit(**overrides)
        assert response.status_code == 201, response.text
        return UUID(response.json()["id"])

    async def assign(self, task_id: UUID, node: RegisteredNode) -> None:
        decision = PlacementDecision(
            outcome="placed",
            strategy="spread",
            summary="placed by the test harness",
            node_id=node.id,
            score=50.0,
        )
        await self.container.tasks.assign(task_id, node.id, decision)

    async def start(self, task_id: UUID, node: RegisteredNode, attempt: int = 1) -> httpx.Response:
        return await self.client.post(
            f"/tasks/{task_id}/started",
            json={"attempt": attempt, "container_id": "c0ffee"},
            headers=node.headers,
        )

    async def finish(
        self,
        task_id: UUID,
        node: RegisteredNode,
        attempt: int = 1,
        reason: str = "exited",
        exit_code: int | None = 0,
        duration: float | None = 1.5,
        **extra: Any,
    ) -> httpx.Response:
        body: dict[str, Any] = {"attempt": attempt, "termination_reason": reason}
        if exit_code is not None:
            body["exit_code"] = exit_code
        if duration is not None:
            body["duration_seconds"] = duration
        body.update(extra)
        return await self.client.post(f"/tasks/{task_id}/result", json=body, headers=node.headers)

    async def get_task(self, task_id: UUID) -> dict[str, Any]:
        response = await self.client.get(f"/tasks/{task_id}", headers=self.operator)
        assert response.status_code == 200, response.text
        return dict(response.json())

    async def get_node(self, node_id: UUID, **params: Any) -> dict[str, Any]:
        response = await self.client.get(f"/nodes/{node_id}", headers=self.operator, params=params)
        assert response.status_code == 200, response.text
        return dict(response.json())

    async def rows(self, statement: str, **params: Any) -> list[Any]:
        async with self.container.engine.connect() as connection:
            return list((await connection.execute(sa.text(statement), params)).all())

    async def scalar(self, statement: str, **params: Any) -> Any:
        (row,) = await self.rows(statement, **params)
        return row[0]

    async def run_sql(self, statement: str, **params: Any) -> None:
        async with self.container.engine.begin() as connection:
            await connection.execute(sa.text(statement), params)

    async def drop_live_state(self, node: RegisteredNode) -> None:
        """Remove the node's Redis hash, as key expiry or a flush would."""
        await self.container.redis.delete(f"{self.settings.redis_key_prefix}node:{node.id}:live")
