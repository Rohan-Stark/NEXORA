import os
import subprocess
import sys
from pathlib import Path

import uvicorn

from nexora_coordinator.core.config import load_settings


def _maybe_migrate() -> None:
    """Run Alembic migrations automatically on PaaS hosts (e.g. Render) when NEXORA_AUTO_MIGRATE=true."""
    if os.environ.get("NEXORA_AUTO_MIGRATE", "").lower() not in ("1", "true", "yes"):
        return
    alembic_ini = Path("alembic.ini")
    if not alembic_ini.is_file():
        alembic_ini = Path(__file__).resolve().parent / "alembic.ini"
    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "-c", str(alembic_ini), "upgrade", "head"],
        check=True,
    )


def main() -> None:
    _maybe_migrate()
    settings = load_settings()
    port = settings.http_port
    if "NEXORA_HTTP_PORT" not in os.environ and os.environ.get("PORT", "").isdigit():
        port = int(os.environ["PORT"])
    uvicorn.run(
        "nexora_coordinator.main:create_app",
        factory=True,
        host=settings.http_host,
        port=port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
