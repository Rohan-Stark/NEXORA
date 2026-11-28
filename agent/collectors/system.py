import platform
import socket
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from nexora_agent.app import osdep
from nexora_agent.collectors.base import CollectionStatus

# Fixed namespace: the same OS machine identifier always maps to the same node identity.
MACHINE_NAMESPACE = uuid.UUID("6c1f0e0e-6f0b-4d77-9a1e-2d7e5c5a3b10")


class SystemInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    hostname: str
    os_type: Literal["windows", "linux", "macos"]
    os_version: str
    arch: Literal["x86_64", "arm64"]
    machine_id: str
    machine_id_source: Literal["os", "generated"]
    python_version: str
    status: CollectionStatus = CollectionStatus.OK


def derive_machine_id(raw: str) -> str:
    """The raw OS identifier is never sent; a name-based UUID derived from it is."""
    return str(uuid.uuid5(MACHINE_NAMESPACE, raw.strip().lower()))


def resolve_machine_id(
    fallback_file: Path, reader: Callable[[], str | None] = osdep.read_machine_id
) -> tuple[str, Literal["os", "generated"]]:
    raw = reader()
    if raw:
        return derive_machine_id(raw), "os"
    try:
        existing = fallback_file.read_text(encoding="ascii").strip()
        return str(uuid.UUID(existing)), "generated"
    except (OSError, ValueError):
        pass
    generated = str(uuid.uuid4())
    fallback_file.parent.mkdir(parents=True, exist_ok=True)
    fallback_file.write_text(generated, encoding="ascii")
    osdep.restrict_to_owner(fallback_file)
    return generated, "generated"


def _hostname() -> str:
    name = socket.gethostname().strip()
    return "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in name) or "unknown-host"


def _os_version() -> str:
    version = platform.platform(terse=False).strip()
    return version[:128] or platform.system()


def collect_system(machine_id_file: Path) -> SystemInfo:
    machine_id, source = resolve_machine_id(machine_id_file)
    return SystemInfo(
        hostname=_hostname(),
        os_type=osdep.os_name(platform.system()),
        os_version=_os_version(),
        arch=osdep.arch_name(platform.machine()),
        machine_id=machine_id,
        machine_id_source=source,
        python_version=platform.python_version(),
        status=CollectionStatus.OK if source == "os" else CollectionStatus.UNAVAILABLE,
    )
