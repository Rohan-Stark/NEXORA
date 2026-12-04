import asyncio

import pytest

from nexora_agent.communication.discovery import discover_coordinators
from nexora_coordinator.core.discovery import DiscoveryResponder

pytestmark = pytest.mark.unit


async def test_discovery_responder_and_client_find_local_coordinator() -> None:
    responder = DiscoveryResponder(port=0, http_port=8000, version="0.1.0")
    await responder.start()
    try:
        assert responder._transport is not None
        sock = responder._transport.get_extra_info("socket")
        bound_port = int(sock.getsockname()[1])
        found = await asyncio.to_thread(
            discover_coordinators, port=bound_port, timeout=0.6, scan_http=False
        )
        assert len(found) >= 1
        assert found[0].http_port == 8000
        assert found[0].version == "0.1.0"
        assert found[0].coordinator_url.endswith(":8000")
    finally:
        await responder.stop()
