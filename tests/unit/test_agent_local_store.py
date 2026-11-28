import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from nexora_agent.exceptions import AgentAlreadyRunning, LocalStoreError
from nexora_agent.state.local_store import (
    SCHEMA_VERSION,
    LocalStore,
    PendingDelivery,
    RunningTaskRecord,
    StoredNode,
)

pytestmark = pytest.mark.unit


def test_missing_file_gives_empty_state(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "state")
    state = store.load()
    assert state.node is None
    assert state.schema_version == SCHEMA_VERSION
    assert (tmp_path / "state").is_dir()


def test_state_round_trips(tmp_path: Path) -> None:
    store = LocalStore(tmp_path)
    store.load()
    node_id, task_id = uuid4(), uuid4()
    now = datetime.now(UTC)
    store.state.node = StoredNode(
        node_id=node_id, node_name="n1", coordinator_url="http://c", registered_at=now
    )
    store.state.last_registration_at = now
    store.state.runtime_state = "idle"
    store.state.running_tasks = [
        RunningTaskRecord(task_id=task_id, attempt=2, pid=123, create_time=1.5)
    ]
    store.state.pending_deliveries = [
        PendingDelivery(
            kind="result",
            task_id=task_id,
            attempt=2,
            payload={"termination_reason": "exited", "exit_code": 0},
            created_at=now,
            attempts=3,
        )
    ]
    store.save()

    reloaded = LocalStore(tmp_path).load()
    assert reloaded.node is not None
    assert reloaded.node.node_id == node_id
    assert reloaded.runtime_state == "idle"
    assert reloaded.running_tasks[0].pid == 123
    assert reloaded.pending_deliveries[0].attempts == 3
    assert reloaded.saved_at is not None
    assert not list(tmp_path.glob("*.tmp"))


def test_node_token_is_never_written(tmp_path: Path) -> None:
    store = LocalStore(tmp_path)
    store.load()
    store.save()
    text = (tmp_path / "state.json").read_text(encoding="utf-8")
    assert "token" not in text.lower()


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"schema_version": 1, "node": 7}'])
def test_corrupt_files_are_quarantined_not_fatal(tmp_path: Path, content: str) -> None:
    (tmp_path / "state.json").write_text(content, encoding="utf-8")
    state = LocalStore(tmp_path).load()
    assert state.node is None
    assert list(tmp_path.glob("state.json.corrupt-*"))
    assert not (tmp_path / "state.json").exists()


def test_newer_schema_is_refused(tmp_path: Path) -> None:
    (tmp_path / "state.json").write_text(json.dumps({"schema_version": 99}), encoding="utf-8")
    with pytest.raises(LocalStoreError, match="newer"):
        LocalStore(tmp_path).load()


def test_unwritable_location_raises_structured_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    store = LocalStore(blocker / "child")
    with pytest.raises(LocalStoreError):
        store.save()


def test_second_instance_is_refused_and_release_allows_retake(tmp_path: Path) -> None:
    first = LocalStore(tmp_path)
    first.acquire_lock()
    second = LocalStore(tmp_path)
    with pytest.raises(AgentAlreadyRunning) as caught:
        second.acquire_lock()
    assert caught.value.code == "agent_already_running"
    first.release_lock()
    second.acquire_lock()
    second.release_lock()
    assert not (tmp_path / "agent.lock").exists()


def test_stale_lock_of_a_dead_process_is_taken_over(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    (tmp_path / "agent.lock").write_text(
        json.dumps({"pid": child.pid, "create_time": time.time() - 1000}), encoding="utf-8"
    )
    store = LocalStore(tmp_path)
    store.acquire_lock()
    assert json.loads((tmp_path / "agent.lock").read_text(encoding="utf-8"))["pid"] == os.getpid()
    store.release_lock()


def test_garbage_lock_file_is_treated_as_stale(tmp_path: Path) -> None:
    (tmp_path / "agent.lock").write_text("garbage", encoding="utf-8")
    store = LocalStore(tmp_path)
    store.acquire_lock()
    store.release_lock()
