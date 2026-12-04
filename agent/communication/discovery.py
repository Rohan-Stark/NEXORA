import json
import socket
import time
from dataclasses import dataclass
from typing import Any

DISCOVERY_PORT = 8478
DISCOVERY_MAGIC = b"NEXORA_DISCOVER_V1"
_MAX_DATAGRAM_BYTES = 4096


@dataclass(frozen=True, slots=True)
class DiscoveredCoordinator:
    """One coordinator found on the local network via UDP discovery."""

    coordinator_url: str
    hostname: str
    version: str
    http_port: int
    source_ip: str


def discover_coordinators(
    *, port: int = DISCOVERY_PORT, timeout: float = 2.0
) -> list[DiscoveredCoordinator]:
    """Broadcast a discovery probe on the local network and return unique coordinators."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.25)
    found: dict[str, DiscoveredCoordinator] = {}
    try:
        sock.bind(("0.0.0.0", 0))  # noqa: S104
        for target in ("255.255.255.255", "127.0.0.1"):
            try:
                sock.sendto(DISCOVERY_MAGIC, (target, port))
            except OSError:
                continue
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                raw, addr = sock.recvfrom(_MAX_DATAGRAM_BYTES)
            except TimeoutError:
                continue
            except OSError:
                break
            parsed = _parse_reply(raw, addr[0])
            if parsed is not None:
                found.setdefault(parsed.coordinator_url, parsed)
    finally:
        sock.close()
    return list(found.values())


def _parse_reply(raw: bytes, source_ip: str) -> DiscoveredCoordinator | None:
    try:
        data: Any = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("service") != "nexora-coordinator":
        return None
    url = data.get("coordinator_url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return None
    return DiscoveredCoordinator(
        coordinator_url=url.rstrip("/"),
        hostname=str(data.get("hostname") or source_ip),
        version=str(data.get("version") or "unknown"),
        http_port=int(data.get("http_port") or 8000),
        source_ip=source_ip,
    )
