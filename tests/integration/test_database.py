import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from support import Stack, admin_sql, run_alembic

import nexora_coordinator.domain.models  # noqa: F401
from nexora_coordinator.database.base import Base

pytestmark = pytest.mark.integration

NODE = {
    "machine_id": "machine-0001",
    "hostname": "worker-1",
    "ip_address": "100.64.0.1",
    "os_type": "linux",
    "arch": "x86_64",
    "cpu_cores": 8,
    "ram_total_mib": 16384,
    "gpu_present": False,
    "gpu_model": None,
    "docker_available": True,
    "agent_version": "0.1.0",
    "token_hash": "a" * 64,
    "status": "online",
}
TASK = {
    "name": "t",
    "image": "alpine",
    "req_cpu_cores": 1,
    "req_memory_mib": 256,
    "timeout_seconds": 60,
}


def insert_sql(table: str, values: dict[str, Any]) -> str:
    target = sa.table(table, *(sa.column(name) for name in values))
    return str(target.insert().values({name: sa.bindparam(name) for name in values}))


async def expect_violation(
    engine: AsyncEngine, constraint: str, table: str, values: dict[str, Any]
) -> None:
    async with engine.connect() as connection:
        with pytest.raises(IntegrityError, match=constraint):
            await connection.execute(sa.text(insert_sql(table, values)), values)
        await connection.rollback()


async def add_node(stack: Stack, **overrides: Any) -> Any:
    values = {**NODE, **overrides}
    values.setdefault("id", str(uuid4()))
    await stack.run_sql(insert_sql("nodes", values), **values)
    return values["id"]


async def add_task(stack: Stack, **overrides: Any) -> Any:
    values = {**TASK, **overrides}
    values.setdefault("id", str(uuid4()))
    await stack.run_sql(insert_sql("tasks", values), **values)
    return values["id"]


@pytest.fixture
def scratch_database(admin_database_url: str) -> Iterator[str]:
    name = f"nexora_scratch_{uuid4().hex[:10]}"
    asyncio.run(admin_sql(admin_database_url, f'CREATE DATABASE "{name}"'))
    yield make_url(admin_database_url).set(database=name).render_as_string(hide_password=False)
    asyncio.run(admin_sql(admin_database_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


async def table_names(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            names = await connection.run_sync(lambda c: set(sa.inspect(c).get_table_names()))
    finally:
        await engine.dispose()
    return names - {"alembic_version"}


async def test_migrations_apply_roll_back_and_reapply(scratch_database: str) -> None:
    modelled = set(Base.metadata.tables)
    run_alembic(scratch_database, "upgrade", "head")
    assert await table_names(scratch_database) == modelled
    run_alembic(scratch_database, "upgrade", "head")  # re-runnable: no-op at head
    run_alembic(scratch_database, "downgrade", "base")
    assert await table_names(scratch_database) == set()
    run_alembic(scratch_database, "upgrade", "head")
    assert await table_names(scratch_database) == modelled


async def test_migration_matches_the_declared_models(stack: Stack) -> None:
    engine = stack.container.engine
    async with engine.connect() as connection:

        def inspect_schema(sync_connection: sa.Connection) -> dict[str, dict[str, set[Any]]]:
            inspector = sa.inspect(sync_connection)
            found: dict[str, dict[str, set[Any]]] = {}
            for table in inspector.get_table_names():
                if table == "alembic_version":
                    continue
                found[table] = {
                    "columns": {c["name"] for c in inspector.get_columns(table)},
                    "checks": {c["name"] for c in inspector.get_check_constraints(table)},
                    "uniques": {c["name"] for c in inspector.get_unique_constraints(table)},
                    "indexes": {i["name"] for i in inspector.get_indexes(table)},
                    "foreign_keys": {
                        (
                            tuple(fk["constrained_columns"]),
                            fk["referred_table"],
                            fk["options"].get("ondelete"),
                        )
                        for fk in inspector.get_foreign_keys(table)
                    },
                }
            return found

        actual = await connection.run_sync(inspect_schema)

    assert set(actual) == set(Base.metadata.tables)
    for name, table in Base.metadata.tables.items():
        declared_checks = {c.name for c in table.constraints if isinstance(c, sa.CheckConstraint)}
        declared_uniques = {c.name for c in table.constraints if isinstance(c, sa.UniqueConstraint)}
        declared_indexes = {i.name for i in table.indexes}
        declared_fks = {
            (
                tuple(col.name for col in fk.columns),
                fk.referred_table.name,
                fk.ondelete,
            )
            for fk in table.foreign_key_constraints
        }
        assert actual[name]["columns"] == {c.name for c in table.columns}, name
        assert actual[name]["checks"] == declared_checks, name
        # Partial unique indexes are reported by PostgreSQL as indexes, not constraints.
        assert actual[name]["uniques"] | actual[name]["indexes"] >= declared_uniques, name
        assert actual[name]["indexes"] >= {i for i in declared_indexes if i}, name
        assert actual[name]["foreign_keys"] == declared_fks, name


@pytest.mark.parametrize(
    ("constraint", "override"),
    [
        ("ck_nodes_machine_id", {"machine_id": "short"}),
        ("ck_nodes_hostname", {"hostname": ""}),
        ("ck_nodes_os_type", {"os_type": "beos"}),
        ("ck_nodes_arch", {"arch": "mips"}),
        ("ck_nodes_cpu_cores", {"cpu_cores": 0}),
        ("ck_nodes_ram_total_mib", {"ram_total_mib": 0}),
        ("ck_nodes_gpu_model", {"gpu_present": True, "gpu_model": None}),
        ("ck_nodes_gpu_model", {"gpu_present": False, "gpu_model": "RTX"}),
        ("ck_nodes_status", {"status": "sleeping"}),
        ("ck_nodes_token_hash", {"token_hash": "short"}),
    ],
)
async def test_node_constraints_reject_invalid_rows(
    stack: Stack, constraint: str, override: dict[str, Any]
) -> None:
    await expect_violation(
        stack.container.engine, constraint, "nodes", {**NODE, "id": str(uuid4()), **override}
    )


async def test_node_uniqueness_is_per_scope_and_token(stack: Stack) -> None:
    await add_node(stack)
    engine = stack.container.engine
    await expect_violation(
        engine,
        "uq_nodes_owner_scope_machine_id",
        "nodes",
        {**NODE, "id": str(uuid4()), "token_hash": "b" * 64},
    )
    await expect_violation(
        engine,
        "uq_nodes_token_hash",
        "nodes",
        {**NODE, "id": str(uuid4()), "machine_id": "machine-0002"},
    )
    await add_node(stack, owner_scope="other", token_hash="c" * 64)


@pytest.mark.parametrize(
    ("constraint", "override"),
    [
        ("ck_tasks_name", {"name": ""}),
        ("ck_tasks_task_type", {"task_type": "vm"}),
        ("ck_tasks_req_cpu_cores", {"req_cpu_cores": 0}),
        ("ck_tasks_req_memory_mib", {"req_memory_mib": 0}),
        ("ck_tasks_req_gpu_model", {"req_gpu": False, "req_gpu_model": "RTX"}),
        ("ck_tasks_req_os_type", {"req_os_type": "beos"}),
        ("ck_tasks_timeout_seconds", {"timeout_seconds": 0}),
        ("ck_tasks_max_attempts", {"max_attempts": 6}),
        ("ck_tasks_status", {"status": "paused"}),
        ("ck_tasks_waiting_has_no_node", {"status": "queued", "assigned_node_id": "NODE"}),
        ("ck_tasks_active_has_node", {"status": "assigned", "attempt": 1}),
        (
            "ck_tasks_assigned_attempt",
            {"status": "running", "assigned_node_id": "NODE", "attempt": 0},
        ),
        ("ck_tasks_completed_at", {"status": "failed"}),
        (
            "ck_tasks_completed_at",
            {"status": "queued", "completed_at": "2026-01-01T00:00:00+00:00"},
        ),
        (
            "ck_tasks_success_started",
            {"status": "success", "attempt": 1, "completed_at": "2026-01-01T00:00:00+00:00"},
        ),
        ("ck_tasks_run_count", {"attempt": 1, "run_count": 2}),
        ("ck_tasks_idempotency", {"idempotency_key": "k"}),
        ("ck_tasks_log_counters", {"log_entry_count": -1}),
    ],
)
async def test_task_constraints_reject_invalid_rows(
    stack: Stack, constraint: str, override: dict[str, Any]
) -> None:
    node_id = await add_node(stack)
    values = {**TASK, "id": str(uuid4()), **override}
    for key, value in list(values.items()):
        if value == "NODE":
            values[key] = node_id
    for key in ("completed_at",):
        if isinstance(values.get(key), str):
            values[key] = datetime.fromisoformat(values[key])
    await expect_violation(stack.container.engine, constraint, "tasks", values)


async def test_idempotency_key_is_unique_per_scope_but_null_is_free(stack: Stack) -> None:
    keyed = {"idempotency_key": "k1", "idempotency_hash": "h"}
    await add_task(stack, **keyed)
    await expect_violation(
        stack.container.engine,
        "uq_tasks_scope_idempotency_key",
        "tasks",
        {**TASK, "id": str(uuid4()), **keyed},
    )
    await add_task(stack, owner_scope="other", **keyed)
    await add_task(stack)
    await add_task(stack)


async def test_child_table_constraints(stack: Stack) -> None:
    node_id = await add_node(stack)
    task_id = await add_task(stack)
    engine = stack.container.engine
    log = {
        "task_id": task_id,
        "attempt": 1,
        "seq": 0,
        "level": "info",
        "stream": "stdout",
        "message": "m",
        "logged_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    await expect_violation(
        engine, "ck_task_logs_message", "task_logs", {**log, "message": "x" * 8193}
    )
    await expect_violation(engine, "ck_task_logs_seq", "task_logs", {**log, "seq": -1})
    await expect_violation(engine, "ck_task_logs_level", "task_logs", {**log, "level": "fatal"})
    await expect_violation(engine, "ck_task_logs_stream", "task_logs", {**log, "stream": "stdin"})
    await stack.run_sql(insert_sql("task_logs", log), **log)
    await expect_violation(engine, "uq_task_logs_task_id_attempt_seq", "task_logs", log)

    result = {
        "task_id": task_id,
        "node_id": node_id,
        "attempt": 1,
        "termination_reason": "exited",
        "exit_code": 0,
        "success": True,
        "duration_seconds": 1,
        "output_location": f"/tasks/{task_id}/logs",
    }
    await expect_violation(
        engine, "ck_execution_results_success", "execution_results", {**result, "success": False}
    )
    await expect_violation(
        engine,
        "ck_execution_results_success",
        "execution_results",
        {**result, "termination_reason": "timeout"},
    )
    await expect_violation(
        engine,
        "ck_execution_results_exit_code",
        "execution_results",
        {**result, "exit_code": None, "success": False},
    )
    await expect_violation(
        engine,
        "ck_execution_results_duration",
        "execution_results",
        {**result, "duration_seconds": -1},
    )
    await stack.run_sql(insert_sql("execution_results", result), **result)
    await expect_violation(engine, "uq_execution_results_task_id", "execution_results", result)

    beat = {
        "node_id": node_id,
        "cpu_usage_percent": 50,
        "ram_usage_percent": 50,
        "disk_usage_percent": 50,
    }
    await expect_violation(
        engine, "ck_heartbeats_cpu_usage", "heartbeats", {**beat, "cpu_usage_percent": 101}
    )
    await expect_violation(
        engine, "ck_heartbeats_gpu_usage", "heartbeats", {**beat, "gpu_usage_percent": -1}
    )

    event = {"task_id": task_id, "to_status": "queued", "attempt": 0}
    await expect_violation(
        engine, "ck_task_events_to_status", "task_events", {**event, "to_status": "paused"}
    )


async def test_foreign_keys_cascade_from_tasks_and_restrict_nodes(stack: Stack) -> None:
    node_id = await add_node(stack)
    task_id = await add_task(stack)
    await stack.run_sql(
        "INSERT INTO task_events (task_id, node_id, to_status, attempt) VALUES (:t, :n, 'queued', 0)",
        t=task_id,
        n=node_id,
    )
    async with stack.container.engine.connect() as connection:
        with pytest.raises(IntegrityError, match="fk_task_events_node_id"):
            await connection.execute(sa.text("DELETE FROM nodes WHERE id = :n"), {"n": node_id})
        await connection.rollback()
    await stack.run_sql("DELETE FROM tasks WHERE id = :t", t=task_id)
    assert await stack.scalar("SELECT count(*) FROM task_events") == 0
    await stack.run_sql("DELETE FROM nodes WHERE id = :n", n=node_id)
    assert await stack.scalar("SELECT count(*) FROM nodes") == 0


async def test_deleting_a_node_cascades_to_its_heartbeats(stack: Stack) -> None:
    node_id = await add_node(stack)
    await stack.run_sql(
        "INSERT INTO heartbeats (node_id, cpu_usage_percent, ram_usage_percent, disk_usage_percent) VALUES (:n, 1, 2, 3)",
        n=node_id,
    )
    await stack.run_sql("DELETE FROM nodes WHERE id = :n", n=node_id)
    assert await stack.scalar("SELECT count(*) FROM heartbeats") == 0
