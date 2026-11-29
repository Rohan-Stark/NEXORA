"""E2E 6: what the dashboard reads is accurate: overview, nodes, tasks, logs and scheduler agree with each other.

The API-level checks run on every machine. The proxy check starts the real production build of the Next.js
dashboard against the cluster when the build exists (`npm run build` in dashboard/); the browser-level suite
that drives it in Chromium is `dashboard/e2e` (Playwright).
"""

import asyncio
import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from agent_process import free_port
from cluster_support import Cluster, python_task
from support import OPERATOR_TOKEN

pytestmark = pytest.mark.e2e

DASHBOARD = Path(__file__).resolve().parents[3] / "dashboard"


async def _workload(cluster: Cluster) -> dict[str, object]:
    agent, node = await cluster.start_agent("dash-node")
    ok = await cluster.submit(**python_task("print('dashboard ok')", name="dash-ok"))
    bad = await cluster.submit(
        **python_task("import sys; print('dashboard bad'); sys.exit(1)", name="dash-bad")
    )
    for task_id in (ok, bad):
        await cluster.wait_status(task_id, ("success", "failed"), agents=(agent,))
    return {"node": node, "ok": ok, "bad": bad}


async def test_overview_nodes_tasks_logs_and_scheduler_agree(cluster: Cluster) -> None:
    work = await _workload(cluster)
    stack = cluster.stack

    async def get(path: str, **params: str) -> httpx.Response:
        return await stack.client.get(path, headers=stack.operator, params=params)

    summary = (await get("/cluster/summary")).json()
    nodes = (await get("/nodes")).json()["items"]
    tasks = (await get("/tasks")).json()["items"]
    history = (await get("/scheduler/history")).json()["items"]
    status = (await get("/scheduler/status")).json()

    # Overview matches the lists it summarises.
    assert summary["nodes"]["total"] == len(nodes) == 1
    assert summary["nodes"]["online"] + summary["nodes"]["busy"] == sum(
        n["status"] != "offline" for n in nodes
    )
    by_status: dict[str, int] = {}
    for task in tasks:
        by_status[task["status"]] = by_status.get(task["status"], 0) + 1
    for name in ("created", "queued", "assigned", "running", "success", "failed"):
        assert summary["tasks"][name] == by_status.get(name, 0), name
    assert summary["tasks"]["total"] == len(tasks) == 2
    assert [t["name"] for t in summary["recent"]["failures"]] == ["dash-bad"]
    assert {t["name"] for t in summary["recent"]["executions"]} == {"dash-ok", "dash-bad"}

    # Nodes: capacity in the overview is the node's own hardware.
    node = nodes[0]
    assert summary["resources"]["cpu_cores"]["total"] == node["cpu_cores"]
    assert summary["resources"]["memory_mib"]["total"] == node["ram_total_mib"]
    assert node["latest_metrics"] is not None and node["allocation"]["active_tasks"] == 0

    # Scheduler: one placed decision per task, each naming the task and node the lists show.
    assert {(h["task_name"], h["outcome"], h["node_hostname"]) for h in history} == {
        ("dash-ok", "placed", "dash-node"),
        ("dash-bad", "placed", "dash-node"),
    }
    assert sum(b["placed"] for b in summary["activity"]) == len(history)
    assert status["enabled"] and status["loop_running"]

    # Logs: exactly what each task printed.
    ok_lines = [e["message"] for e in await cluster.logs(work["ok"]) if e["stream"] == "stdout"]  # type: ignore[arg-type]
    bad_lines = [e["message"] for e in await cluster.logs(work["bad"]) if e["stream"] == "stdout"]  # type: ignore[arg-type]
    assert ok_lines == ["dashboard ok"] and bad_lines == ["dashboard bad"]


@pytest_asyncio.fixture
async def dashboard_url(cluster: Cluster) -> AsyncIterator[str]:
    next_bin = DASHBOARD / "node_modules" / "next" / "dist" / "bin" / "next"
    node = shutil.which("node")
    if node is None or not next_bin.exists() or not (DASHBOARD / ".next" / "BUILD_ID").exists():
        pytest.skip("the dashboard is not built (cd dashboard && npm ci && npm run build)")
    port = free_port()
    process = subprocess.Popen(  # noqa: S603 - fixed argument list
        [node, str(next_bin), "start", "-p", str(port), "-H", "127.0.0.1"],
        cwd=DASHBOARD,
        env={
            "PATH": os.environ["PATH"],
            "NEXORA_COORDINATOR_URL": cluster.url,
            "NEXORA_OPERATOR_TOKEN": OPERATOR_TOKEN,
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient() as client:
            for _ in range(200):
                try:
                    if (await client.get(f"{url}/dashboard")).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.25)
            else:
                raise AssertionError("the dashboard did not start")
        yield url
    finally:
        process.kill()
        process.wait(10)


async def test_the_dashboard_serves_the_same_data_through_its_token_proxy(
    cluster: Cluster, dashboard_url: str
) -> None:
    await _workload(cluster)
    async with httpx.AsyncClient(base_url=dashboard_url, timeout=20) as browser:
        for page in (
            "/dashboard",
            "/nodes",
            "/tasks",
            "/tasks/new",
            "/logs",
            "/scheduler",
            "/health",
        ):
            assert (await browser.get(page)).status_code == 200, page

        via_proxy = (await browser.get("/api/coordinator/cluster/summary")).json()
        direct = (
            await cluster.stack.client.get("/cluster/summary", headers=cluster.stack.operator)
        ).json()
        for key in ("nodes", "tasks", "resources"):
            assert via_proxy[key] == direct[key], key

        tasks = (await browser.get("/api/coordinator/tasks")).json()["items"]
        assert {t["name"] for t in tasks} == {"dash-ok", "dash-bad"}

        # The browser never holds the token, and agent-facing operations are not reachable through the proxy.
        assert OPERATOR_TOKEN not in (await browser.get("/dashboard")).text
        refused = await browser.post("/api/coordinator/nodes/heartbeat", json={})
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "NOT_ALLOWED"
