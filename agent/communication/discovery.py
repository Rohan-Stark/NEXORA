import ipaddress
import json
import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any

import httpx
import psutil

DISCOVERY_PORT = 8478
INVITE_PORT = 8479
DEFAULT_HTTP_PORT = 8000
DISCOVERY_MAGIC = b"NEXORA_DISCOVER_V1"
INVITE_MAGIC = b"NEXORA_INVITE_V1"
_MAX_DATAGRAM_BYTES = 4096


@dataclass(frozen=True, slots=True)
class DiscoveredCoordinator:
    """One coordinator found on the local network."""

    coordinator_url: str
    hostname: str
    version: str
    http_port: int
    source_ip: str


def _local_ipv4_networks() -> list[tuple[str, ipaddress.IPv4Network]]:
    """Return active non-loopback IPv4 interface addresses and their networks."""
    networks: list[tuple[str, ipaddress.IPv4Network]] = []
    seen: set[str] = set()
    for addrs in psutil.net_if_addrs().values():
        for addr in addrs:
            if addr.family != socket.AF_INET or not addr.address:
                continue
            if addr.address.startswith(("127.", "169.254.")):
                continue
            netmask = addr.netmask or "255.255.255.0"
            try:
                iface = ipaddress.IPv4Interface(f"{addr.address}/{netmask}")
            except ValueError:
                continue
            key = f"{addr.address}/{iface.network.prefixlen}"
            if key not in seen:
                seen.add(key)
                networks.append((addr.address, iface.network))
    return networks


def _udp_discover(port: int, timeout: float) -> dict[str, DiscoveredCoordinator]:
    found: dict[str, DiscoveredCoordinator] = {}
    targets: list[tuple[str, str]] = [("0.0.0.0", "255.255.255.255"), ("127.0.0.1", "127.0.0.1")]  # noqa: S104
    for local_ip, network in _local_ipv4_networks():
        targets.append((local_ip, str(network.broadcast_address)))
        targets.append((local_ip, "255.255.255.255"))

    sockets: list[socket.socket] = []
    try:
        for bind_ip, dest_ip in targets:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(0.2)
            try:
                sock.bind((bind_ip, 0))
                sock.sendto(DISCOVERY_MAGIC, (dest_ip, port))
                sockets.append(sock)
            except OSError:
                sock.close()

        deadline = time.monotonic() + timeout
        while sockets and time.monotonic() < deadline:
            for sock in list(sockets):
                try:
                    raw, addr = sock.recvfrom(_MAX_DATAGRAM_BYTES)
                except TimeoutError:
                    continue
                except OSError:
                    sockets.remove(sock)
                    sock.close()
                    continue
                parsed = _parse_reply(raw, addr[0])
                if parsed is not None:
                    found.setdefault(parsed.coordinator_url, parsed)
            if found:
                break
    finally:
        for sock in sockets:
            sock.close()
    return found


def _probe_http_host(ip: str, http_port: int, timeout: float) -> DiscoveredCoordinator | None:
    try:
        with socket.create_connection((ip, http_port), timeout=timeout):
            pass
    except OSError:
        return None
    url = f"http://{ip}:{http_port}"
    try:
        response = httpx.get(
            f"{url}/",
            headers={"Accept": "application/json"},
            timeout=1.0,
            follow_redirects=False,
        )
        if response.status_code != 200:
            return None
        data: Any = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("service") != "nexora-coordinator":
        return None
    return DiscoveredCoordinator(
        coordinator_url=url,
        hostname=str(data.get("hostname") or ip),
        version=str(data.get("version") or "unknown"),
        http_port=http_port,
        source_ip=ip,
    )


def _http_subnet_discover(http_port: int, timeout: float) -> dict[str, DiscoveredCoordinator]:
    """Probe local /24 subnets over TCP/HTTP when routers or firewalls drop UDP broadcasts."""
    candidates: list[str] = []
    seen_ips: set[str] = set()
    for local_ip, network in _local_ipv4_networks():
        scan_net = (
            network
            if network.prefixlen >= 24
            else ipaddress.IPv4Network(f"{local_ip}/24", strict=False)
        )
        for host in scan_net.hosts():
            ip = str(host)
            if ip not in seen_ips:
                seen_ips.add(ip)
                candidates.append(ip)
    if "127.0.0.1" not in seen_ips:
        candidates.append("127.0.0.1")

    found: dict[str, DiscoveredCoordinator] = {}
    probe_timeout = min(max(timeout * 0.15, 0.2), 0.35)
    with ThreadPoolExecutor(max_workers=128) as pool:
        futures = [pool.submit(_probe_http_host, ip, http_port, probe_timeout) for ip in candidates]
        for future in as_completed(futures):
            match = future.result()
            if match is not None:
                found.setdefault(match.coordinator_url, match)
    return found


def discover_coordinators(
    *,
    port: int = DISCOVERY_PORT,
    http_port: int = DEFAULT_HTTP_PORT,
    timeout: float = 2.0,
    scan_http: bool = True,
) -> list[DiscoveredCoordinator]:
    """Find Nexora coordinators on the local network via UDP broadcast and HTTP subnet fallback."""
    found = _udp_discover(port=port, timeout=min(timeout, 1.0))
    if not found and scan_http and http_port > 0:
        found = _http_subnet_discover(http_port=http_port, timeout=timeout)
    return list(found.values())


def parse_invite_datagram(raw: bytes) -> dict[str, Any] | None:
    """Parse a UDP invite push sent by a Nexora coordinator."""
    prefix = INVITE_MAGIC + b"\n"
    if not raw.startswith(prefix):
        return None
    try:
        data: Any = json.loads(raw[len(prefix) :].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if (
        not isinstance(data, dict)
        or data.get("service") != "nexora-coordinator"
        or data.get("type") != "connect_invite"
        or not isinstance(data.get("code"), str)
        or not data["code"].strip()
        or not isinstance(data.get("coordinator_url"), str)
        or not data["coordinator_url"].startswith(("http://", "https://"))
    ):
        return None
    return data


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
        http_port=int(data.get("http_port") or DEFAULT_HTTP_PORT),
        source_ip=source_ip,
    )
