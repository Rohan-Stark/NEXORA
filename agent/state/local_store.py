import contextlib
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import psutil
from pydantic import BaseModel, Field, ValidationError

from nexora_agent.app.osdep import restrict_to_owner
from nexora_agent.exceptions import AgentAlreadyRunning, LocalStoreError
from nexora_agent.logging import get_logger

SCHEMA_VERSION = 1
STATE_FILE = "state.json"
LOCK_FILE = "agent.lock"
_log = get_logger(__name__)


class StoredNode(BaseModel):
    node_id: UUID
    node_name: str
    coordinator_url: str
    registered_at: datetime


class RunningTaskRecord(BaseModel):
    """A child process started by this agent, kept so a restarted agent can clean up leftovers."""

    task_id: UUID
    attempt: int
    pid: int
    create_time: float


class PendingDelivery(BaseModel):
    """A `started` or `result` report the coordinator has not acknowledged yet."""

    kind: Literal["started", "result"]
    task_id: UUID
    attempt: int
    payload: dict[str, Any]
    created_at: datetime
    attempts: int = 0


class PendingLogBatch(BaseModel):
    task_id: UUID
    attempt: int
    entries: list[dict[str, Any]]
    created_at: datetime


class LocalState(BaseModel):
    """Everything the agent persists. The node token is deliberately not stored (DM-0028)."""

    schema_version: int = SCHEMA_VERSION
    machine_id_fallback: str | None = None
    node: StoredNode | None = None
    last_registration_at: datetime | None = None
    runtime_state: str | None = None
    saved_at: datetime | None = None
    running_tasks: list[RunningTaskRecord] = Field(default_factory=list)
    pending_deliveries: list[PendingDelivery] = Field(default_factory=list)
    pending_logs: list[PendingLogBatch] = Field(default_factory=list)


class LocalStore:
    """JSON file persistence with atomic writes and a single-instance lock."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.state = LocalState()
        self._lock_held = False

    @property
    def path(self) -> Path:
        return self.directory / STATE_FILE

    @property
    def lock_path(self) -> Path:
        return self.directory / LOCK_FILE

    def load(self) -> LocalState:
        self.directory.mkdir(parents=True, exist_ok=True)
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            self.state = LocalState()
            return self.state
        except OSError as error:
            raise LocalStoreError(
                f"cannot read local state: {error}", path=str(self.path)
            ) from error
        try:
            data = json.loads(raw)
            version = int(data.get("schema_version", 0))
        except (ValueError, AttributeError):
            return self._quarantine("not valid JSON")
        if version > SCHEMA_VERSION:
            raise LocalStoreError(
                f"local state schema {version} is newer than this agent supports ({SCHEMA_VERSION})",
                path=str(self.path),
            )
        try:
            self.state = LocalState.model_validate(data)
        except ValidationError:
            return self._quarantine("does not match the expected schema")
        return self.state

    def _quarantine(self, reason: str) -> LocalState:
        target = self.path.with_name(f"{STATE_FILE}.corrupt-{int(time.time())}")
        with contextlib.suppress(OSError):
            os.replace(self.path, target)
        _log.warning("local_store.corrupt", reason=reason, moved_to=str(target))
        self.state = LocalState()
        return self.state

    def save(self) -> None:
        self.state.saved_at = datetime.now(UTC)
        temporary = self.path.with_name(f"{STATE_FILE}.tmp")
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with temporary.open("w", encoding="utf-8") as handle:
                handle.write(self.state.model_dump_json(indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            restrict_to_owner(temporary)
            self._replace(temporary)
        except OSError as error:
            raise LocalStoreError(
                f"cannot write local state: {error}", path=str(self.path)
            ) from error

    def _replace(self, temporary: Path) -> None:
        for attempt in range(5):
            try:
                os.replace(temporary, self.path)
                return
            except PermissionError:
                # Windows refuses to replace a file another process (a scanner) briefly holds open.
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def acquire_lock(self) -> None:
        """One agent per state directory; a stale lock from a dead process is taken over."""
        self.directory.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()
        record = {"pid": pid, "create_time": psutil.Process(pid).create_time()}
        for _ in range(2):
            try:
                descriptor = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._lock_owner_alive():
                    raise AgentAlreadyRunning(
                        "another agent already uses this state directory",
                        directory=str(self.directory),
                    ) from None
                with contextlib.suppress(OSError):
                    self.lock_path.unlink()
                continue
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            self._lock_held = True
            return
        raise AgentAlreadyRunning("could not take the agent lock", directory=str(self.directory))

    def _lock_owner_alive(self) -> bool:
        try:
            data = json.loads(self.lock_path.read_text(encoding="utf-8"))
            process = psutil.Process(int(data["pid"]))
            return bool(abs(process.create_time() - float(data["create_time"])) < 1.0)
        except (OSError, ValueError, KeyError, TypeError, psutil.Error):
            return False

    def release_lock(self) -> None:
        if self._lock_held:
            with contextlib.suppress(OSError):
                self.lock_path.unlink()
            self._lock_held = False
