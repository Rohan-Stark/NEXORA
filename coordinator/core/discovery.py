import asyncio
import json
import socket
from typing import Any

from nexora_coordinator.core.logger import get_logger

DISCOVERY_PORT = 8478
INVITE_PORT = 8479
DISCOVERY_MAGIC = b"NEXORA_DISCOVER_V1"
INVITE_MAGIC = b"NEXORA_INVITE_V1"

_log = get_logger(__name__)


def _route_ip_for(peer_ip: str) -> str:
    """Return the local interface IP address used to reach `peer_ip`."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((peer_ip, 9))
        return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, http_port: int, version: str) -> None:
        self._http_port = http_port
        self._version = version
        self._hostname = socket.gethostname()
        self._transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        if isinstance(transport, asyncio.DatagramTransport):
            self._transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if self._transport is None or not data.startswith(DISCOVERY_MAGIC):
            return
        local_ip = _route_ip_for(addr[0])
        payload: dict[str, Any] = {
            "service": "nexora-coordinator",
            "version": self._version,
            "hostname": self._hostname,
            "http_port": self._http_port,
            "invite_port": INVITE_PORT,
            "coordinator_url": f"http://{local_ip}:{self._http_port}",
        }
        self._transport.sendto(json.dumps(payload).encode("utf-8"), addr)


def broadcast_invite(
    *,
    code: str,
    http_port: int,
    target_name: str | None,
    target_ip: str | None,
    message: str | None,
    expires_at: str,
    port: int = INVITE_PORT,
) -> None:
    """Best-effort UDP push so nearby listeners pop up the invite request immediately."""
    hostname = socket.gethostname()
    destinations: list[str] = ["255.255.255.255", "127.0.0.1"]
    if target_ip:
        destinations.insert(0, target_ip)
    seen: set[str] = set()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for dest in destinations:
            if dest in seen:
                continue
            seen.add(dest)
            local_ip = _route_ip_for(dest) if dest != "255.255.255.255" else _route_ip_for("1.1.1.1")
            payload: dict[str, Any] = {
                "service": "nexora-coordinator",
                "type": "connect_invite",
                "code": code,
                "server_hostname": hostname,
                "coordinator_url": f"http://{local_ip}:{http_port}",
                "target_name": target_name,
                "target_ip": target_ip,
                "message": message,
                "expires_at": expires_at,
            }
            data = INVITE_MAGIC + b"\n" + json.dumps(payload).encode("utf-8")
            try:
                sock.sendto(data, (dest, port))
            except OSError:
                continue
    except OSError as error:
        _log.debug("invite.broadcast_skipped", reason=str(error))
    finally:
        sock.close()


class DiscoveryResponder:
    """UDP LAN discovery responder so nearby devices can locate the coordinator without manual IPs."""

    def __init__(self, port: int, http_port: int, version: str) -> None:
        self._port = port
        self._http_port = http_port
        self._version = version
        self._transport: asyncio.DatagramTransport | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind(("0.0.0.0", self._port))  # noqa: S104
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _DiscoveryProtocol(self._http_port, self._version),
                sock=sock,
            )
            self._transport = transport
            _log.info("discovery.listening", port=self._port, http_port=self._http_port)
        except OSError as error:
            sock.close()
            _log.warning("discovery.unavailable", port=self._port, reason=str(error))

    async def stop(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None
