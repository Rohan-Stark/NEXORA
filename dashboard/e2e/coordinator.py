"""Start a real coordinator for the dashboard's Playwright suite.

Creates a throwaway database, applies the real Alembic migrations, clears the Redis keys under a dedicated
prefix and serves the coordinator on the port given by E2E_COORDINATOR_PORT. PostgreSQL and Redis come from
NEXORA_TEST_DATABASE_URL and NEXORA_TEST_REDIS_URL (the same variables the Python test-suite uses).
"""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import asyncpg
import redis
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
DATABASE = "nexora_dashboard_e2e"
PREFIX = "dashboard-e2e:"
JOIN_TOKEN = "dmj_" + "e2ejoin" * 6
OPERATOR_TOKEN = "dmo_" + "e2eoper" * 6


def admin_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


async def recreate_database(admin_url: str) -> None:
    connection = await asyncpg.connect(admin_dsn(admin_url))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{DATABASE}" WITH (FORCE)')
        await connection.execute(f'CREATE DATABASE "{DATABASE}"')
    finally:
        await connection.close()


def main() -> None:
    admin_url = os.environ["NEXORA_TEST_DATABASE_URL"]
    redis_url = os.environ["NEXORA_TEST_REDIS_URL"]
    port = int(os.environ.get("E2E_COORDINATOR_PORT", "18000"))
    database_url = admin_url.rsplit("/", 1)[0] + f"/{DATABASE}"

    asyncio.run(recreate_database(admin_url))
    environment = {
        "NEXORA_APP_ENV": "test",
        "NEXORA_LOG_LEVEL": "WARNING",
        "NEXORA_DATABASE_URL": database_url,
        "NEXORA_REDIS_URL": redis_url,
        "NEXORA_REDIS_KEY_PREFIX": PREFIX,
        "NEXORA_SECRET_KEY": "e2e-secret-" + "k" * 40,
        "NEXORA_AUTH_JOIN_TOKEN": JOIN_TOKEN,
        "NEXORA_AUTH_OPERATOR_TOKEN": OPERATOR_TOKEN,
        "NEXORA_HTTP_HOST": "127.0.0.1",
        "NEXORA_HTTP_PORT": str(port),
        "NEXORA_AGENT_HEARTBEAT_INTERVAL_SECONDS": "5",
        "NEXORA_LIVENESS_OFFLINE_AFTER_SECONDS": "3600",
        "NEXORA_LIVENESS_PERSIST_INTERVAL_SECONDS": "30",
        "NEXORA_SCHEDULER_INTERVAL_SECONDS": "1",
        "NEXORA_SCHEDULER_OVERLOAD_THRESHOLD_PERCENT": "100",
    }
    os.environ.update(environment)
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT / "coordinator",
        check=True,
        env=os.environ.copy(),
    )
    client = redis.Redis.from_url(redis_url)
    for key in client.scan_iter(match=f"{PREFIX}*"):
        client.delete(key)
    client.close()
    uvicorn.run(
        "nexora_coordinator.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
