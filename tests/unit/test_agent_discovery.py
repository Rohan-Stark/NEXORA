import json
import socket
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from nexora_agent.communication import discovery

pytestmark = pytest.mark.unit


def _invite_frame(payload: dict[str, Any]) -> bytes:
    return discovery.INVITE_MAGIC + b"\n" + json.dumps(payload).encode("utf-8")


def _valid_invite(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "service": "nexora-coordinator",
        "type": "connect_invite",
        "code": "NXR-4K9P",
        "server_hostname": "lab-server",
        "coordinator_url": "http://192.168.1.10:8000",
        "target_name": "rahul-laptop",
        "target_ip": "192.168.1.25",
        "message": "Join the lab cluster",
        "expires_at": "2026-12-27T12:00:00+00:00",
    }
    payload.update(overrides)
    return payload


def test_parse_invite_datagram_accepts_valid_payload() -> None:
    payload = _valid_invite()
    parsed = discovery.parse_invite_datagram(_invite_frame(payload))
    assert parsed == payload


@pytest.mark.parametrize(
    "raw",
    [
        b"WRONG_MAGIC\n{}",
        discovery.INVITE_MAGIC + b" " + b"{}",
        discovery.INVITE_MAGIC + b"\n\xff\xfe",
        discovery.INVITE_MAGIC + b"\nnot-json",
        discovery.INVITE_MAGIC + b"\n[]",
        _invite_frame(_valid_invite(service="other-service")),
        _invite_frame(_valid_invite(type="other_type")),
        _invite_frame(_valid_invite(code=123)),
        _invite_frame(_valid_invite(code="   ")),
        _invite_frame(_valid_invite(coordinator_url=456)),
        _invite_frame(_valid_invite(coordinator_url="ftp://192.168.1.10:8000")),
    ],
)
def test_parse_invite_datagram_rejects_malformed_payloads(raw: bytes) -> None:
    assert discovery.parse_invite_datagram(raw) is None


def test_parse_reply_validates_and_normalizes_url() -> None:
    raw = json.dumps(
        {
            "service": "nexora-coordinator",
            "version": "0.1.0",
            "hostname": "",
            "http_port": 8080,
            "coordinator_url": "http://10.0.0.5:8080/",
        }
    ).encode("utf-8")
    parsed = discovery._parse_reply(raw, "10.0.0.5")
    assert parsed == discovery.DiscoveredCoordinator(
        coordinator_url="http://10.0.0.5:8080",
        hostname="10.0.0.5",
        version="0.1.0",
        http_port=8080,
        source_ip="10.0.0.5",
    )

    assert discovery._parse_reply(b"{bad", "10.0.0.5") is None
    assert discovery._parse_reply(b'{"service":"other"}', "10.0.0.5") is None
    assert (
        discovery._parse_reply(
            b'{"service":"nexora-coordinator","coordinator_url":"tcp://10.0.0.5:8000"}',
            "10.0.0.5",
        )
        is None
    )


def test_local_ipv4_networks_filters_loopback_link_local_and_deduplicates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_ifaces = {
        "lo": [SimpleNamespace(family=socket.AF_INET, address="127.0.0.1", netmask="255.0.0.0")],
        "apipa": [
            SimpleNamespace(family=socket.AF_INET, address="169.254.1.5", netmask="255.255.0.0")
        ],
        "v6": [SimpleNamespace(family=socket.AF_INET6, address="::1", netmask=None)],
        "bad": [SimpleNamespace(family=socket.AF_INET, address="not-an-ip", netmask="255.0.0.0")],
        "lan": [
            SimpleNamespace(family=socket.AF_INET, address="192.168.1.42", netmask="255.255.255.0"),
            SimpleNamespace(family=socket.AF_INET, address="192.168.1.42", netmask="255.255.255.0"),
        ],
    }
    monkeypatch.setattr(discovery.psutil, "net_if_addrs", lambda: fake_ifaces)
    networks = discovery._local_ipv4_networks()
    assert len(networks) == 1
    assert networks[0][0] == "192.168.1.42"
    assert str(networks[0][1]) == "192.168.1.0/24"


def test_probe_http_host_matches_coordinator_and_rejects_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _DummyConn:
        def __enter__(self) -> None:
            return None

        def __exit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(discovery.socket, "create_connection", lambda *_a, **_kw: _DummyConn())

    def _ok_get(*_a: Any, **_kw: Any) -> httpx.Response:
        return httpx.Response(
            200,
            json={"service": "nexora-coordinator", "hostname": "lab", "version": "0.2.0"},
        )

    monkeypatch.setattr(discovery.httpx, "get", _ok_get)
    found = discovery._probe_http_host("192.168.1.9", 8000, 0.2)
    assert found == discovery.DiscoveredCoordinator(
        coordinator_url="http://192.168.1.9:8000",
        hostname="lab",
        version="0.2.0",
        http_port=8000,
        source_ip="192.168.1.9",
    )

    monkeypatch.setattr(
        discovery.httpx,
        "get",
        lambda *_a, **_kw: httpx.Response(200, json={"service": "something-else"}),
    )
    assert discovery._probe_http_host("192.168.1.9", 8000, 0.2) is None

    monkeypatch.setattr(
        discovery.httpx, "get", lambda *_a, **_kw: httpx.Response(503, text="down")
    )
    assert discovery._probe_http_host("192.168.1.9", 8000, 0.2) is None


def test_discover_coordinators_falls_back_to_http_when_udp_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = discovery.DiscoveredCoordinator(
        coordinator_url="http://192.168.1.9:8000",
        hostname="lab",
        version="0.1.0",
        http_port=8000,
        source_ip="192.168.1.9",
    )
    monkeypatch.setattr(discovery, "_udp_discover", lambda **_kw: {})
    monkeypatch.setattr(
        discovery, "_http_subnet_discover", lambda **_kw: {expected.coordinator_url: expected}
    )
    assert discovery.discover_coordinators(timeout=1.0, scan_http=True) == [expected]
    assert discovery.discover_coordinators(timeout=1.0, scan_http=False) == []
