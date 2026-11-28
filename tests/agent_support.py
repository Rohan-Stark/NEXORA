"""Shared helpers for the agent's tests.

`ScriptedCoordinator` is a real HTTP server on a loopback socket whose answers a test scripts. It exists to
exercise the agent's transport-failure handling (5xx, 401, slow or dropped connections, outages) offline.
Protocol correctness is not asserted against it: `test_agent_contract.py` checks the agent's wire models
against the coordinator's own schemas, and the integration and e2e tests run against the real coordinator.
"""

import asyncio
import json
import socket
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import UUID, uuid4

from nexora_agent.app.application import AgentApplication
from nexora_agent.app.container import build_container
from nexora_agent.collectors.docker import DockerInfo
from nexora_agent.collectors.snapshot import HardwareCollector
from nexora_agent.config.settings import AgentSettings
from nexora_coordinator.schemas.nodes import HeartbeatResponse, NodeRegisterResponse

JOIN_TOKEN = "dmj_" + "j" * 40
NODE_TOKEN = "dmn_" + "n" * 40


@dataclass
class Reply:
    status: int = 200
    body: Any = None
    delay: float = 0.0
    drop: bool = False
    raw: bytes | None = None


@dataclass
class RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]
    body: Any
    at: float = field(default_factory=time.monotonic)


class ScriptedCoordinator:
    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self._routes: list[tuple[str, deque[Reply], Reply]] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                return

            def do_POST(self) -> None:
                outer._serve(self)

            do_GET = do_POST  # noqa: N815 - http.server dispatches on this exact name

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "ScriptedCoordinator":
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def on(self, pattern: str, *replies: Reply) -> None:
        """Answer requests whose path matches `pattern` (glob) with `replies` in turn, then the last."""
        with self._lock:
            self._routes.insert(0, (pattern, deque(replies[:-1]), replies[-1]))

    def clear_routes(self) -> None:
        with self._lock:
            self._routes.clear()

    def requests_to(self, pattern: str) -> list[RecordedRequest]:
        with self._lock:
            return [r for r in self.requests if fnmatch(r.path, pattern)]

    def _serve(self, handler: BaseHTTPRequestHandler) -> None:
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode(errors="replace")
        with self._lock:
            self.requests.append(
                RecordedRequest(handler.command, handler.path, dict(handler.headers.items()), body)
            )
            reply = Reply(404, error_body("not_found", "no scripted route"))
            for pattern, queue, last in self._routes:
                if fnmatch(handler.path, pattern):
                    reply = queue.popleft() if queue else last
                    break
        if reply.delay:
            time.sleep(reply.delay)
        if reply.drop:
            handler.connection.close()
            return
        payload = (
            reply.raw
            if reply.raw is not None
            else json.dumps(reply.body if reply.body is not None else {}).encode()
        )
        try:
            handler.send_response(reply.status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(payload)))
            handler.end_headers()
            handler.wfile.write(payload)
        except OSError:
            pass


@contextmanager
def scripted_coordinator() -> Iterator[ScriptedCoordinator]:
    server = ScriptedCoordinator().start()
    try:
        yield server
    finally:
        server.stop()


def unused_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def error_body(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "correlation_id": "test-correlation"}}


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def register_reply(node_id: UUID | None = None, token: str = NODE_TOKEN, **config: int) -> Reply:
    """A registration answer validated against the coordinator's own response model."""
    node_id = node_id or uuid4()
    now = now_iso()
    body = {
        "node": {
            "id": str(node_id),
            "hostname": "agent-test",
            "ip_address": "127.0.0.1",
            "os_type": "linux",
            "cpu_cores": 4,
            "ram_total_mib": 8192,
            "gpu_present": False,
            "gpu_model": None,
            "status": "online",
            "registered_at": now,
            "last_seen_at": now,
            "latest_metrics": None,
            "allocation": {
                "reserved_cpu_cores": 0,
                "reserved_memory_mib": 0,
                "gpu_reserved": False,
                "active_tasks": 0,
            },
            "arch": "x86_64",
            "os_version": "test",
            "agent_version": "0.1.0.dev0",
            "docker_available": False,
            "status_changed_at": now,
            "metrics_history": [],
            "active_task_ids": [],
        },
        "node_token": token,
        "config": {
            "heartbeat_interval_seconds": 5,
            "offline_after_seconds": 45,
            "log_batch_max_entries": 500,
            "log_batch_max_bytes": 1_048_576,
            "log_message_max_bytes": 8192,
            **config,
        },
        "server_time": now,
    }
    return Reply(201, NodeRegisterResponse.model_validate(body).model_dump(mode="json"))


def heartbeat_reply(
    assignments: list[dict[str, Any]] | None = None,
    stops: list[dict[str, Any]] | None = None,
    status: str = "online",
) -> Reply:
    body = {
        "server_time": now_iso(),
        "node_status": status,
        "heartbeat_interval_seconds": 5,
        "assignments": assignments or [],
        "stop_tasks": stops or [],
    }
    return Reply(200, HeartbeatResponse.model_validate(body).model_dump(mode="json"))


def assignment(
    command: list[str] | None, *, task_id: UUID | None = None, attempt: int = 1, timeout: int = 30
) -> dict[str, Any]:
    return {
        "task_id": str(task_id or uuid4()),
        "attempt": attempt,
        "name": "agent-test-task",
        "image": "python:3.12-alpine",
        "command": command,
        "environment": {},
        "required_resources": {"cpu_cores": 1.0, "memory_mib": 256, "gpu": False},
        "timeout_seconds": timeout,
    }


def quick_collector(tmp_path: Any, host: str | None = "127.0.0.1") -> HardwareCollector:
    """Real discovery of CPU, memory, disk, network; GPU and Docker probes fail fast and deterministically."""

    def no_gpu_tools(args: Any, timeout: float) -> str:
        raise FileNotFoundError(args[0])

    return HardwareCollector(
        tmp_path / "work",
        tmp_path,
        coordinator_host=host,
        gpu_runner=no_gpu_tools,
        docker_probe=lambda: DockerInfo(available=False, detail="docker not used in this test"),
    )


class AgentHarness:
    """One agent process-in-a-task wired to a scripted coordinator, with helpers to wait on its behaviour."""

    def __init__(
        self,
        coordinator: ScriptedCoordinator,
        tmp_path: Any,
        engine: Any = None,
        docker_client: Any = None,
        **overrides: Any,
    ) -> None:
        values: dict[str, Any] = {
            "coordinator_url": coordinator.url,
            "join_token": JOIN_TOKEN,
            "state_dir": tmp_path / "state",
            "node_name": "harness-node",
            "heartbeat_interval": 0.1,
            "retry_base_delay": 0.01,
            "retry_max_delay": 0.05,
            "retry_max_attempts": 3,
            "retry_jitter": 0.0,
            "log_flush_interval": 0.05,
            "log_final_flush_timeout": 2.0,
            "shutdown_grace_seconds": 5.0,
            "kill_grace_seconds": 1.0,
            "offline_after_failed_heartbeats": 2,
            "health_port": 0,
            "http_timeout": 2.0,
            "http_connect_timeout": 1.0,
            "execution_engine": "local",
        }
        values.update(overrides)
        self.settings = AgentSettings(_env_file=None, **values)
        self.coordinator = coordinator
        self.container = build_container(self.settings, engine=engine, docker_client=docker_client)
        self.application = AgentApplication(self.container)
        self.stop_event = asyncio.Event()
        self.exit_code: int | None = None
        self._task: asyncio.Task[int] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self.application.run(self.stop_event))

    async def stop(self, timeout: float = 20.0) -> int:
        self.stop_event.set()
        assert self._task is not None
        self.exit_code = await asyncio.wait_for(self._task, timeout)
        return self.exit_code

    async def wait_exit(self, timeout: float = 20.0) -> int:
        assert self._task is not None
        self.exit_code = await asyncio.wait_for(self._task, timeout)
        return self.exit_code

    async def until(
        self, predicate: Callable[[], bool], timeout: float = 15.0, what: str = ""
    ) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate():
            if self._task is not None and self._task.done() and not predicate():
                raise AssertionError(
                    f"agent exited ({self._task.result()}) while waiting for {what}"
                )
            if loop.time() > deadline:
                raise AssertionError(f"timed out waiting for {what or predicate}")
            await asyncio.sleep(0.02)

    @property
    def state(self) -> str:
        return str(self.container.state.state.value)

    @property
    def health_port(self) -> int:
        assert self.container.health is not None
        return self.container.health.port


def ok_route(coordinator: ScriptedCoordinator, node_id: UUID | None = None) -> UUID:
    """Register, heartbeat, log and report endpoints all answering successfully."""
    node_id = node_id or uuid4()
    coordinator.on("/nodes/register", register_reply(node_id))
    coordinator.on("/nodes/heartbeat", heartbeat_reply())
    coordinator.on(
        "/tasks/*/logs",
        Reply(200, {"accepted": 1, "duplicates": 0, "dropped": 0, "truncated": False}),
    )
    coordinator.on("/tasks/*/started", Reply(200, {"task_id": str(uuid4()), "status": "running"}))
    coordinator.on("/tasks/*/result", Reply(200, {"task_id": str(uuid4()), "status": "success"}))
    return node_id
