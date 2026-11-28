import ipaddress
import socket
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import psutil
from pydantic import BaseModel, ConfigDict

from nexora_agent.collectors.base import CollectionStatus

AddressesReader = Callable[[], Mapping[str, Sequence[Any]]]
StatsReader = Callable[[], Mapping[str, Any]]
RouteProbe = Callable[[str], str | None]


class NetworkInterface(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    is_up: bool
    addresses: list[str]


class NetworkInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    interfaces: list[NetworkInterface]
    primary_ip: str
    status: CollectionStatus = CollectionStatus.OK


def route_probe(host: str) -> str | None:
    """The local address the OS would use to reach `host`; connecting a UDP socket sends nothing."""
    try:
        family, _, _, _, target = socket.getaddrinfo(host, 9, type=socket.SOCK_DGRAM)[0]
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect(target)
            return str(probe.getsockname()[0]).split("%")[0]
    except OSError:
        return None


def _usable(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address.split("%", maxsplit=1)[0])
    except ValueError:
        return False
    return not (parsed.is_loopback or parsed.is_link_local or parsed.is_unspecified)


def collect_network(
    coordinator_host: str | None = None,
    *,
    addresses_reader: AddressesReader = psutil.net_if_addrs,
    stats_reader: StatsReader = psutil.net_if_stats,
    probe: RouteProbe = route_probe,
) -> NetworkInfo:
    status = CollectionStatus.OK
    interfaces: list[NetworkInterface] = []
    try:
        stats = stats_reader()
        for name, addresses in addresses_reader().items():
            ips = [
                str(item.address).split("%")[0]
                for item in addresses
                if item.family in (socket.AF_INET, socket.AF_INET6)
            ]
            state = stats.get(name)
            interfaces.append(
                NetworkInterface(
                    name=name, is_up=bool(state.isup) if state else False, addresses=ips
                )
            )
    except PermissionError:
        status = CollectionStatus.PERMISSION_DENIED
    except OSError:
        status = CollectionStatus.UNAVAILABLE

    primary = probe(coordinator_host) if coordinator_host else None
    if primary is None or not _usable(primary):
        candidates = [
            ip
            for interface in interfaces
            if interface.is_up
            for ip in interface.addresses
            if _usable(ip) and ":" not in ip
        ]
        primary = candidates[0] if candidates else "127.0.0.1"
    return NetworkInfo(interfaces=interfaces, primary_ip=primary, status=status)
