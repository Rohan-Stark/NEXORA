"""Run the agent as a separate operating-system process, configured only through its environment."""

import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

JOIN_TOKEN = "dmj_" + "j" * 40

# Agents derive a node's identity from the operating system's machine id, so several agents on one computer
# would be one node. Tests that need a fleet make each agent fall back to the id it generates in its state dir.
SEPARATE_MACHINE = (
    "import nexora_agent.collectors.system as system; "
    "system.resolve_machine_id.__defaults__ = (lambda: None,); "
    "from nexora_agent.main import main; raise SystemExit(main())"
)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class AgentProcess:
    def __init__(
        self,
        url: str,
        tmp_path: Path,
        name: str = "e2e-node",
        separate_machine: bool = False,
        **env: str,
    ) -> None:
        self.url = url
        self.separate_machine = separate_machine
        self.state_dir = tmp_path / "agent-state"
        self.log_path = tmp_path / "agent.log"
        self.health_port = free_port()
        self.name = name
        self._extra_env = env
        self._process: subprocess.Popen[bytes] | None = None
        self._log: Any = None

    def start(self) -> None:
        env = {
            **os.environ,
            "NEXORA_AGENT_COORDINATOR_URL": self.url,
            "NEXORA_AGENT_JOIN_TOKEN": JOIN_TOKEN,
            "NEXORA_AGENT_NODE_NAME": self.name,
            "NEXORA_AGENT_NODE_TAGS": "e2e,test",
            "NEXORA_AGENT_ENVIRONMENT": "test",
            "NEXORA_AGENT_HEARTBEAT_INTERVAL": "0.3",
            "NEXORA_AGENT_STATE_DIR": str(self.state_dir),
            "NEXORA_AGENT_HEALTH_PORT": str(self.health_port),
            "NEXORA_AGENT_RETRY_BASE_DELAY": "0.1",
            "NEXORA_AGENT_RETRY_MAX_DELAY": "0.5",
            "NEXORA_AGENT_LOG_FLUSH_INTERVAL": "0.2",
            "NEXORA_AGENT_LOG_LEVEL": "INFO",
            "NEXORA_AGENT_EXECUTION_ENGINE": "local",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
            **self._extra_env,
        }
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self._log = self.log_path.open("wb")
        self._process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-c", SEPARATE_MACHINE]
            if self.separate_machine
            else [sys.executable, "-m", "nexora_agent"],
            env=env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def wait(self, timeout: float = 30.0) -> int:
        """Wait for the process to exit on its own (no signal is sent)."""
        assert self._process is not None
        try:
            return self._process.wait(timeout)
        finally:
            if self._log is not None:
                self._log.close()

    def stop(self, timeout: float = 25.0) -> int:
        """Ask for a graceful shutdown the way an operator or service manager would."""
        assert self._process is not None
        if self._process.poll() is None:
            if sys.platform == "win32":
                os.kill(self._process.pid, signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
            else:
                self._process.send_signal(signal.SIGTERM)
        try:
            code = self._process.wait(timeout)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait(10)
            raise AssertionError(f"the agent did not stop gracefully:\n{self.output()}") from None
        finally:
            if self._log is not None:
                self._log.close()
        return code

    def output(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def log_events(self) -> list[dict[str, Any]]:
        events = []
        for line in self.output().splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        return events

    async def health(self) -> dict[str, Any] | None:
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                response = await client.get(f"http://127.0.0.1:{self.health_port}/health")
            return dict(response.json())
        except (httpx.HTTPError, ValueError):
            return None

    def kill(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.kill()
            self._process.wait(10)
        if self._log is not None and not self._log.closed:
            self._log.close()
