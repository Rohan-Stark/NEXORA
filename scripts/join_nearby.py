"""Discover a nearby Nexora coordinator on the local network and join this device as a worker node.

Examples:
    python scripts/join_nearby.py --token dmj_...
    python scripts/join_nearby.py --coordinator http://192.168.1.3:8000 --token dmj_... --tags laptop,linux
"""

import argparse
import importlib.util
import os
import socket
import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if importlib.util.find_spec("nexora_agent") is None:
    for candidate in (
        _ROOT / ".venv" / "Scripts" / "python.exe",
        _ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.is_file() and Path(sys.executable).resolve() != candidate.resolve():
            raise SystemExit(
                subprocess.run([str(candidate), str(Path(__file__).resolve()), *sys.argv[1:]], check=False).returncode
            )
    sys.exit(
        "nexora_agent is not installed in this Python environment.\n"
        "Run these commands first:\n"
        "  python -m venv .venv\n"
        "  .\\.venv\\Scripts\\python.exe -m pip install -e ./agent"
    )

from nexora_agent.communication.discovery import (  # noqa: E402
    DEFAULT_HTTP_PORT,
    DISCOVERY_PORT,
    discover_coordinators,
)


def _docker_ready() -> bool:
    try:
        import docker

        client = docker.from_env(timeout=3)
        try:
            client.ping()
            return True
        finally:
            client.close()
    except Exception:
        return False


def _pick_coordinator(
    explicit_url: str | None, port: int, http_port: int, timeout: float
) -> str:
    if explicit_url:
        return explicit_url.strip().rstrip("/")
    print(f"Scanning local network for a Nexora coordinator (UDP {port} / HTTP {http_port})...", flush=True)
    matches = discover_coordinators(port=port, http_port=http_port, timeout=timeout)
    if not matches:
        sys.exit(
            "No coordinator found on the local network. Pass --coordinator http://<host-ip>:8000 "
            "or make sure the coordinator is running and reachable."
        )
    if len(matches) == 1:
        chosen = matches[0]
        print(
            f"Found coordinator '{chosen.hostname}' (v{chosen.version}) at {chosen.coordinator_url}",
            flush=True,
        )
        return chosen.coordinator_url
    print("Found multiple coordinators:")
    for idx, item in enumerate(matches, start=1):
        print(f"  [{idx}] {item.hostname} -> {item.coordinator_url} (v{item.version})")
    selection = input(f"Select coordinator [1-{len(matches)}] (default 1): ").strip()
    chosen_idx = int(selection) - 1 if selection.isdigit() else 0
    chosen = matches[max(0, min(chosen_idx, len(matches) - 1))]
    return chosen.coordinator_url


def main() -> int:
    parser = argparse.ArgumentParser(description="Join this device to a nearby Nexora cluster.")
    parser.add_argument(
        "--coordinator",
        help="Coordinator URL (e.g. http://192.168.1.3:8000). Auto-discovered on LAN if omitted.",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("NEXORA_AGENT_JOIN_TOKEN", ""),
        help="Cluster join token (dmj_...). Defaults to NEXORA_AGENT_JOIN_TOKEN.",
    )
    parser.add_argument(
        "--name",
        default=os.environ.get("NEXORA_AGENT_NODE_NAME") or socket.gethostname(),
        help="Display name for this device (defaults to hostname).",
    )
    parser.add_argument(
        "--tags",
        default=os.environ.get("NEXORA_AGENT_NODE_TAGS", ""),
        help="Comma-separated node tags (e.g. laptop,room:lab).",
    )
    parser.add_argument(
        "--engine",
        choices=["auto", "docker", "local"],
        default="auto",
        help="Execution engine (auto selects docker if available, otherwise local).",
    )
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DISCOVERY_PORT,
        help="UDP discovery port (default 8478).",
    )
    parser.add_argument(
        "--http-port",
        type=int,
        default=DEFAULT_HTTP_PORT,
        help="Coordinator HTTP port for subnet fallback scan (default 8000).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=2.0,
        help="LAN discovery timeout in seconds (default 2.0).",
    )
    args = parser.parse_args()

    token = args.token.strip()
    if not token:
        token = input("Enter cluster join token (dmj_...): ").strip()
    if not token:
        sys.exit("A join token (--token dmj_...) is required.")

    coordinator_url = _pick_coordinator(
        args.coordinator, args.discovery_port, args.http_port, args.timeout
    )
    engine = ("docker" if _docker_ready() else "local") if args.engine == "auto" else args.engine
    state_dir = Path.home() / ".nexora-agent" / args.name

    env = {
        **os.environ,
        "NEXORA_AGENT_COORDINATOR_URL": coordinator_url,
        "NEXORA_AGENT_JOIN_TOKEN": token,
        "NEXORA_AGENT_NODE_NAME": args.name,
        "NEXORA_AGENT_STATE_DIR": str(state_dir),
        "NEXORA_AGENT_EXECUTION_ENGINE": engine,
    }
    if args.tags:
        env["NEXORA_AGENT_NODE_TAGS"] = args.tags

    print(
        f"Joining '{args.name}' -> {coordinator_url} (engine: {engine}, state: {state_dir})",
        flush=True,
    )
    completed = subprocess.run([sys.executable, "-m", "nexora_agent"], env=env, check=False)
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
