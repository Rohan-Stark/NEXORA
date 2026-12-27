"""Start a whole Nexora cluster on this machine for development, rehearsal and demos.

    python scripts/dev_cluster.py                       # coordinator + dashboard + 1 agent (Docker engine)
    python scripts/dev_cluster.py --engine local        # no Docker on this machine: agents run tasks as processes
    python scripts/dev_cluster.py --agents 3            # three agents (each gets its own node identity)
    python scripts/dev_cluster.py --simulated-nodes 3   # plus heartbeat-only Windows/Linux/macOS/GPU nodes

PostgreSQL and Redis must already be running (`docker compose up -d`, or your own); their URLs come from `.env`
(see `.env.example`). Tokens are generated for this run unless `.env` sets them. Press Ctrl-C to stop everything.

Simulated nodes register, heartbeat and report through the public API like any agent but only *pretend* to run a
task (a few log lines, then success): they exist so placement decisions, explanations, logs and results can be shown
with a mixed fleet (a GPU node, Windows, macOS) from one laptop. Real nodes on other machines are the real demo
(see docs/demo/demo-script.md).
"""

import argparse
import asyncio
import contextlib
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".nexora-dev"

# Agents on one computer would share the operating system's machine id and so be one node; for a rehearsal each
# agent falls back to an identity generated in its own state directory.
SEPARATE_MACHINE = (
    "import nexora_agent.collectors.system as s; s.resolve_machine_id.__defaults__ = (lambda: None,); "
    "from nexora_agent.main import main; raise SystemExit(main())"
)


def load_env() -> dict[str, str]:
    values: dict[str, str] = {}
    path = ROOT / ".env"
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = re.sub(
                r"\$\{([A-Za-z0-9_]+)\}",
                lambda m: values.get(m.group(1), os.environ.get(m.group(1), "")),
                value.strip(),
            )
    merged = {**values, **{k: v for k, v in os.environ.items() if k.startswith("NEXORA_")}}
    merged.setdefault(
        "NEXORA_DATABASE_URL",
        "postgresql+asyncpg://nexora:change_me_local_only@127.0.0.1:5432/nexora",
    )
    merged.setdefault("NEXORA_REDIS_URL", "redis://:change_me_local_only@127.0.0.1:6379/0")
    for key, prefix, size in (
        ("NEXORA_SECRET_KEY", "", 48),
        ("NEXORA_AUTH_JOIN_TOKEN", "dmj_", 32),
        ("NEXORA_AUTH_OPERATOR_TOKEN", "dmo_", 32),
    ):
        if not merged.get(key):
            merged[key] = prefix + secrets.token_urlsafe(size)
    return merged


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


async def check_services(env: dict[str, str]) -> None:
    import asyncpg
    import redis.asyncio as aioredis

    try:
        connection = await asyncpg.connect(
            env["NEXORA_DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://"), timeout=5
        )
        await connection.close()
    except Exception as error:
        sys.exit(
            f"PostgreSQL is not reachable ({error}). Start it with `docker compose up -d` or fix NEXORA_DATABASE_URL in .env."
        )
    client = aioredis.Redis.from_url(env["NEXORA_REDIS_URL"])
    try:
        await client.ping()
    except Exception as error:
        sys.exit(
            f"Redis is not reachable ({error}). Start it with `docker compose up -d` or fix NEXORA_REDIS_URL in .env."
        )
    finally:
        await client.aclose()


def spawn(
    name: str, command: list[str], env: dict[str, str], cwd: Path = ROOT
) -> subprocess.Popen[bytes]:
    STATE.mkdir(exist_ok=True)
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    with (STATE / f"{name}.log").open("wb") as out:
        return subprocess.Popen(
            command, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=flags
        )


async def wait_http(
    url: str,
    what: str,
    timeout: float = 90.0,
    process: subprocess.Popen[bytes] | None = None,
) -> None:
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient() as client:
        while time.monotonic() < deadline:
            if process is not None and process.poll() is not None:
                sys.exit(
                    f"{what} exited with code {process.returncode} before becoming ready; see {STATE}"
                )
            try:
                if (await client.get(url, timeout=3)).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
    sys.exit(f"{what} did not become ready in time; see {STATE}")


async def simulated_nodes(coordinator: str, join: str, count: int) -> None:
    """Register heartbeat-only nodes (mixed OS, some with a GPU) and keep them alive until cancelled."""
    kinds = [
        ("sim-linux-gpu", "linux", "RTX 4090", 16, 65536),
        ("sim-windows", "windows", None, 12, 32768),
        ("sim-macos", "macos", None, 10, 24576),
        ("sim-linux", "linux", None, 8, 16384),
    ]
    async with httpx.AsyncClient(base_url=coordinator, timeout=10) as client:
        fleet = []
        for index in range(count):
            hostname, os_type, gpu, cores, ram = kinds[index % len(kinds)]
            suffix = "" if index < len(kinds) else f"-{index // len(kinds) + 1}"
            body = {
                "machine_id": f"simulated-{hostname}{suffix}-{secrets.token_hex(4)}",
                "hostname": f"{hostname}{suffix}",
                "ip_address": f"100.64.0.{10 + index}",
                "os_type": os_type,
                "os_version": "simulated",
                "arch": "x86_64",
                "cpu_cores": cores,
                "ram_total_mib": ram,
                "gpu_present": gpu is not None,
                "gpu_model": gpu,
                "docker_available": True,
                "agent_version": "simulated",
            }
            response = await client.post(
                "/nodes/register", json=body, headers={"Authorization": f"Bearer {join}"}
            )
            response.raise_for_status()
            data = response.json()
            fleet.append(
                {
                    "id": data["node"]["id"],
                    "token": data["node_token"],
                    "session": str(uuid.uuid4()),
                    "gpu": gpu is not None,
                    "n": 0,
                    "running": {},
                }
            )
        log(
            f"{count} simulated node(s) online (they rehearse tasks: a few log lines, then success)"
        )
        background: set[asyncio.Task[None]] = set()
        try:
            while True:
                for node in fleet:
                    node["n"] += 1
                    response = await client.post(
                        "/nodes/heartbeat",
                        headers={"Authorization": f"Bearer {node['token']}"},
                        json={
                            "node_id": node["id"],
                            "session_id": node["session"],
                            "sequence": node["n"],
                            "cpu_usage_percent": 8 + (node["n"] % 7),
                            "ram_usage_percent": 30.0,
                            "gpu_usage_percent": 3.0 if node["gpu"] else None,
                            "disk_usage_percent": 40.0,
                            "docker_available": True,
                            "active_tasks": [
                                {"task_id": task_id, "attempt": attempt}
                                for task_id, attempt in node["running"].items()
                            ],
                        },
                    )
                    for assignment in (
                        response.json().get("assignments", []) if response.is_success else []
                    ):
                        if assignment["task_id"] not in node["running"]:
                            node["running"][assignment["task_id"]] = assignment["attempt"]
                            job = asyncio.create_task(rehearse_task(client, node, assignment))
                            background.add(job)
                            job.add_done_callback(background.discard)
                await asyncio.sleep(3)
        finally:
            for job in background:
                job.cancel()


async def rehearse_task(
    client: httpx.AsyncClient, node: dict[str, Any], assignment: dict[str, Any]
) -> None:
    """Pretend to run an assigned task through the real reporting API: started, log lines, then a successful result."""
    headers = {"Authorization": f"Bearer {node['token']}"}
    task_id, attempt = assignment["task_id"], assignment["attempt"]
    lines = [
        ("system", f"[simulated node] pulling {assignment['image']}"),
        ("system", "[simulated node] container started"),
        ("stdout", "step 1/3: loading data"),
        ("stdout", "step 2/3: computing"),
        ("stdout", "step 3/3: writing results"),
    ]
    started = time.monotonic()
    try:
        await client.post(
            f"/tasks/{task_id}/started",
            headers=headers,
            json={"attempt": attempt, "container_id": f"simulated-{task_id[:8]}"},
        )
        for seq, (stream, message) in enumerate(lines):
            await asyncio.sleep(1.5)
            entry = {
                "seq": seq,
                "level": "info",
                "stream": stream,
                "message": message,
                "timestamp": datetime.now(UTC).isoformat(),
            }
            await client.post(
                f"/tasks/{task_id}/logs",
                headers=headers,
                json={"attempt": attempt, "entries": [entry]},
            )
        await client.post(
            f"/tasks/{task_id}/result",
            headers=headers,
            json={
                "attempt": attempt,
                "termination_reason": "exited",
                "exit_code": 0,
                "duration_seconds": round(time.monotonic() - started, 3),
            },
        )
    finally:
        node["running"].pop(task_id, None)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--agents", type=int, default=1)
    parser.add_argument("--engine", choices=["docker", "local"], default="docker")
    parser.add_argument("--simulated-nodes", type=int, default=0)
    parser.add_argument("--no-dashboard", action="store_true")
    parser.add_argument(
        "--host",
        default=os.environ.get("NEXORA_HTTP_HOST", "0.0.0.0"),  # noqa: S104
        help="coordinator host",
    )
    parser.add_argument("--port", type=int, default=8000, help="coordinator port")
    parser.add_argument(
        "--dashboard-host",
        default=os.environ.get("NEXORA_DASHBOARD_HOST", "0.0.0.0"),  # noqa: S104
        help="dashboard bind host",
    )
    parser.add_argument("--dashboard-port", type=int, default=3000)
    parser.add_argument(
        "--require-docker",
        action="store_true",
        help="Reject nearby nodes that do not have Docker installed",
    )
    args = parser.parse_args()

    env = {**os.environ, **load_env()}
    require_container = (
        "true"
        if args.require_docker
        else env.get("NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME", "false")
    )
    env.update(
        {
            "NEXORA_HTTP_HOST": args.host,
            "NEXORA_HTTP_PORT": str(args.port),
            "NEXORA_SCHEDULER_REQUIRE_CONTAINER_RUNTIME": require_container,
        }
    )
    await check_services(env)

    log("applying database migrations")
    migration = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT / "coordinator",
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if migration.returncode != 0:
        detail = (migration.stderr or migration.stdout).strip()
        sys.exit(f"database migration failed (exit {migration.returncode}): {detail}")

    children: list[subprocess.Popen[bytes]] = []
    coordinator_url = f"http://127.0.0.1:{args.port}"
    try:
        coordinator_proc = spawn("coordinator", [sys.executable, "-m", "nexora_coordinator"], env)
        children.append(coordinator_proc)
        await wait_http(f"{coordinator_url}/health", "the coordinator", process=coordinator_proc)
        log(f"coordinator ready at {coordinator_url} (logs: {STATE / 'coordinator.log'})")

        for index in range(args.agents):
            state_dir = STATE / f"agent-{index + 1}"
            state_dir.mkdir(parents=True, exist_ok=True)
            node_name = (
                env.get("NEXORA_AGENT_NODE_NAME") or socket.gethostname()
                if args.agents == 1
                else f"dev-node-{index + 1}"
            )
            agent_env = {
                **env,
                "NEXORA_AGENT_COORDINATOR_URL": coordinator_url,
                "NEXORA_AGENT_JOIN_TOKEN": env["NEXORA_AUTH_JOIN_TOKEN"],
                "NEXORA_AGENT_NODE_NAME": node_name,
                "NEXORA_AGENT_STATE_DIR": str(state_dir),
                "NEXORA_AGENT_EXECUTION_ENGINE": args.engine,
                "NEXORA_AGENT_HEALTH_PORT": str(8477 + index),
                "NEXORA_AGENT_ENVIRONMENT": "development",
            }
            command = (
                [sys.executable, "-c", SEPARATE_MACHINE]
                if args.agents > 1
                else [sys.executable, "-m", "nexora_agent"]
            )
            children.append(spawn(f"agent-{index + 1}", command, agent_env))
        if args.agents:
            log(
                f"{args.agents} agent(s) starting with the {args.engine} engine (logs: {STATE}/agent-N.log)"
            )

        if not args.no_dashboard:
            dashboard = ROOT / "dashboard"
            node, npm = shutil.which("node"), shutil.which("npm")
            if node is None or npm is None or not (dashboard / "node_modules").exists():
                log("dashboard skipped: run `cd dashboard && npm ci` first (needs Node 20+)")
            else:
                dash_env = {
                    **env,
                    "NEXORA_COORDINATOR_URL": coordinator_url,
                    "NEXORA_OPERATOR_TOKEN": env["NEXORA_AUTH_OPERATOR_TOKEN"],
                }
                next_bin = str(dashboard / "node_modules" / "next" / "dist" / "bin" / "next")
                mode = "start" if (dashboard / ".next" / "BUILD_ID").exists() else "dev"
                dashboard_proc = spawn(
                    "dashboard",
                    [node, next_bin, mode, "-p", str(args.dashboard_port), "-H", args.dashboard_host],
                    dash_env,
                    dashboard,
                )
                children.append(dashboard_proc)
                await wait_http(
                    f"http://127.0.0.1:{args.dashboard_port}/dashboard",
                    "the dashboard",
                    180,
                    process=dashboard_proc,
                )
                log(f"dashboard ready at http://127.0.0.1:{args.dashboard_port}  (next {mode})")

        tasks = []
        if args.simulated_nodes:
            tasks.append(
                asyncio.create_task(
                    simulated_nodes(
                        coordinator_url, env["NEXORA_AUTH_JOIN_TOKEN"], args.simulated_nodes
                    )
                )
            )
        log("operator token for API calls: " + env["NEXORA_AUTH_OPERATOR_TOKEN"])
        log("running; press Ctrl-C to stop")
        try:
            while True:
                for child in children:
                    if child.poll() is not None:
                        sys.exit(
                            f"a child process exited with code {child.returncode}; see {STATE}"
                        )
                await asyncio.sleep(1)
        finally:
            for task in tasks:
                task.cancel()
    finally:
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(15)
            except subprocess.TimeoutExpired:
                child.kill()
        log("stopped")


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
