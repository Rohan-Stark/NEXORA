"""Discover a nearby Nexora coordinator and join this device — by accepting a server invite or using a token.

Examples:
    python scripts/join_nearby.py                        # wait for a connect invite from the server (recommended!)
    python scripts/join_nearby.py --code NXR-4K9P        # accept a specific invite code and connect
    python scripts/join_nearby.py --token dmj_...        # direct join with the master join token
    python scripts/join_nearby.py --coordinator http://192.168.1.3:8000 --name rahul-laptop
"""

import argparse
import contextlib
import importlib.util
import os
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if importlib.util.find_spec("nexora_agent") is None:
    for candidate in (
        _ROOT / ".venv" / "Scripts" / "python.exe",
        _ROOT / ".venv" / "bin" / "python",
    ):
        if candidate.is_file() and Path(sys.executable).resolve() != candidate.resolve():
            raise SystemExit(
                subprocess.run(
                    [str(candidate), str(Path(__file__).resolve()), *sys.argv[1:]], check=False
                ).returncode
            )
    sys.exit(
        "nexora_agent is not installed in this Python environment.\n"
        "Run these commands first:\n"
        "  python -m venv .venv\n"
        "  .\\.venv\\Scripts\\python.exe -m pip install -e ./agent"
    )

import httpx  # noqa: E402
import psutil  # noqa: E402

from nexora_agent.communication.discovery import (  # noqa: E402
    DEFAULT_HTTP_PORT,
    DISCOVERY_PORT,
    INVITE_PORT,
    discover_coordinators,
    parse_invite_datagram,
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


def _detect_os_type() -> str | None:
    system = platform.system().lower()
    if system == "windows":
        return "windows"
    if system == "darwin":
        return "macos"
    if system == "linux":
        return "linux"
    return None


def _detect_gpu_model() -> str | None:
    nvidia = shutil.which("nvidia-smi")
    if not nvidia:
        return None
    try:
        out = subprocess.check_output(
            [nvidia, "--query-gpu=name", "--format=csv,noheader"],
            stderr=subprocess.DEVNULL,
            timeout=3,
            text=True,
        )
        first = out.strip().splitlines()[0].strip() if out.strip() else ""
        return first[:128] or None
    except Exception:
        return None


def _safe_node_name(raw: str) -> str:
    """Sanitize a device display name or hostname to satisfy `AgentSettings.node_name`."""
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in raw.strip())
    return cleaned.strip(".")[:253] or "unknown-host"


def _notify_desktop(title: str, body: str) -> None:
    """Best-effort desktop notification so a friend immediately notices an incoming invite."""
    system = platform.system().lower()
    with contextlib.suppress(OSError):
        if system == "darwin":
            exe = shutil.which("osascript")
            if exe:
                safe_title = title.replace("\\", "\\\\").replace('"', "'")
                safe_body = body.replace("\\", "\\\\").replace('"', "'")
                subprocess.Popen(
                    [exe, "-e", f'display notification "{safe_body}" with title "{safe_title}"'],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        elif system == "linux":
            exe = shutil.which("notify-send")
            if exe:
                subprocess.Popen(
                    [exe, "--", title, body],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        elif system == "windows":
            exe = shutil.which("powershell")
            if exe:
                safe_title = title.replace("'", "''")
                safe_body = body.replace("'", "''")
                ps_script = (
                    "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                    "ContentType = WindowsRuntime] > $null; "
                    "$tpl = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
                    "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
                    "$txt = $tpl.GetElementsByTagName('text'); "
                    f"$txt.Item(0).AppendChild($tpl.CreateTextNode('{safe_title}')) > $null; "
                    f"$txt.Item(1).AppendChild($tpl.CreateTextNode('{safe_body}')) > $null; "
                    "$toast = [Windows.UI.Notifications.ToastNotification]::new($tpl); "
                    "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Nexora').Show($toast)"
                )
                subprocess.Popen(
                    [exe, "-NoProfile", "-NonInteractive", "-Command", ps_script],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )


def _pick_coordinator(
    explicit_url: str | None, port: int, http_port: int, timeout: float
) -> str:
    if explicit_url:
        return explicit_url.strip().rstrip("/")
    print(
        f"Scanning local network for a Nexora coordinator (UDP {port} / HTTP {http_port})...",
        flush=True,
    )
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


def _start_udp_invite_listener(
    invite_port: int, out_queue: list[dict[str, Any]], lock: threading.Lock, stop: threading.Event
) -> None:
    """Listen for instant UDP invite pushes from the coordinator."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", invite_port))  # noqa: S104
    except OSError:
        sock.close()
        return
    sock.settimeout(0.5)
    try:
        while not stop.is_set():
            try:
                raw, _ = sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            parsed = parse_invite_datagram(raw)
            if parsed is not None:
                with lock:
                    out_queue.append(parsed)
    finally:
        sock.close()


def _prompt_invite(invite: dict[str, Any], auto_accept: bool) -> bool:
    code = str(invite.get("code", ""))
    server = str(invite.get("server_hostname") or "Nexora Server")
    coord = str(invite.get("coordinator_url") or "")
    target = invite.get("target_name") or "Anyone nearby"
    msg = invite.get("message") or "Connect this device to share compute."
    print("\n" + "=" * 62, flush=True)
    print("  NEXORA CONNECT INVITE RECEIVED", flush=True)
    print(f"  From server: {server} ({coord})", flush=True)
    print(f"  Invite code: {code}", flush=True)
    print(f"  For:         {target}", flush=True)
    print(f"  Message:     {msg}", flush=True)
    print("=" * 62, flush=True)
    _notify_desktop(f"Nexora Invite from {server}", f"Code {code}: {msg}")
    if auto_accept:
        print("Auto-accept enabled; accepting invite...", flush=True)
        return True
    answer = input("Accept and connect this laptop to the server? [Y/n]: ").strip().lower()
    return answer in ("", "y", "yes")


def _respond_invite(coordinator_url: str, code: str, action: str, hostname: str) -> dict[str, Any]:
    normalized = code.strip().upper()
    response = httpx.post(
        f"{coordinator_url}/invites/{normalized}/respond",
        json={"action": action, "hostname": hostname[:253] or "unknown-host"},
        timeout=10.0,
    )
    response.raise_for_status()
    data: dict[str, Any] = response.json()
    return data


def _launch_agent(
    *,
    coordinator_url: str,
    token: str,
    node_name: str,
    tags: str,
    engine_choice: str,
) -> int:
    engine = ("docker" if _docker_ready() else "local") if engine_choice == "auto" else engine_choice
    safe_name = _safe_node_name(node_name)
    state_dir = Path.home() / ".nexora-agent" / safe_name
    env = {
        **os.environ,
        "NEXORA_AGENT_COORDINATOR_URL": coordinator_url,
        "NEXORA_AGENT_JOIN_TOKEN": token,
        "NEXORA_AGENT_NODE_NAME": safe_name,
        "NEXORA_AGENT_STATE_DIR": str(state_dir),
        "NEXORA_AGENT_EXECUTION_ENGINE": engine,
    }
    if tags:
        env["NEXORA_AGENT_NODE_TAGS"] = tags

    print(
        f"\nConnecting '{safe_name}' -> {coordinator_url} (engine: {engine}, state: {state_dir})",
        flush=True,
    )
    completed = subprocess.run([sys.executable, "-m", "nexora_agent"], env=env, check=False)
    return int(completed.returncode)


def _wait_for_invite(args: argparse.Namespace) -> tuple[str, str]:
    coordinator_url = _pick_coordinator(
        args.coordinator, args.discovery_port, args.http_port, args.timeout
    )
    safe_name = _safe_node_name(args.name)
    device_id = f"{safe_name[:118]}-{secrets.token_hex(4)}"
    os_type = _detect_os_type()
    cpu_cores = psutil.cpu_count(logical=True) or 1
    ram_total_mib = max(64, int(psutil.virtual_memory().total // (1024 * 1024)))
    gpu_model = _detect_gpu_model()
    docker_ok = _docker_ready()

    presence_payload: dict[str, Any] = {
        "device_id": device_id,
        "hostname": (socket.gethostname().strip() or "unknown-host")[:253],
        "display_name": (args.name.strip() or safe_name)[:128],
        "source": "listener",
        "os_type": os_type,
        "cpu_cores": cpu_cores,
        "ram_total_mib": ram_total_mib,
        "gpu_model": gpu_model,
        "docker_available": docker_ok,
    }

    push_queue: list[dict[str, Any]] = []
    push_lock = threading.Lock()
    stop_event = threading.Event()
    listener = threading.Thread(
        target=_start_udp_invite_listener,
        args=(args.invite_port, push_queue, push_lock, stop_event),
        daemon=True,
    )
    listener.start()

    print(
        f"Listening for connect invites from {coordinator_url} as '{args.name}' "
        f"({os_type or 'unknown'}, {cpu_cores} cores, {ram_total_mib // 1024} GiB RAM, "
        f"docker={'yes' if docker_ok else 'no'})...\n"
        "Your device is now visible on the server's 'Connect device' panel. Press Ctrl-C to exit.",
        flush=True,
    )

    seen_codes: set[str] = set()
    try:
        while True:
            candidates: list[dict[str, Any]] = []
            with push_lock:
                while push_queue:
                    candidates.append(push_queue.pop(0))

            try:
                resp = httpx.post(
                    f"{coordinator_url}/invites/presence",
                    json=presence_payload,
                    timeout=5.0,
                )
                if resp.is_success:
                    data = resp.json()
                    for inv in data.get("invites", []):
                        candidates.append(inv)
            except httpx.HTTPError:
                pass

            for invite in candidates:
                code = str(invite.get("code", "")).upper()
                if not code or code in seen_codes:
                    continue
                seen_codes.add(code)
                accepted = _prompt_invite(invite, args.auto_accept)
                if accepted:
                    try:
                        reply = _respond_invite(
                            coordinator_url, code, "accept", socket.gethostname()
                        )
                        ticket = reply.get("registration_token")
                        if not ticket:
                            print("Server did not return a registration ticket.", flush=True)
                            continue
                        return coordinator_url, str(ticket)
                    except httpx.HTTPError as err:
                        print(f"Could not accept invite {code}: {err}", flush=True)
                else:
                    with contextlib.suppress(httpx.HTTPError):
                        _respond_invite(coordinator_url, code, "decline", socket.gethostname())
                    print(f"Declined invite {code}. Continuing to listen...", flush=True)
            time.sleep(2.5)
    finally:
        stop_event.set()


def main() -> int:
    parser = argparse.ArgumentParser(description="Join this device to a nearby Nexora cluster.")
    parser.add_argument(
        "--coordinator",
        help="Coordinator URL (e.g. http://192.168.1.3:8000). Auto-discovered on LAN if omitted.",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("NEXORA_AGENT_JOIN_TOKEN", ""),
        help="Optional cluster join token (dmj_...) for direct join without an invite.",
    )
    parser.add_argument(
        "--code",
        help="Accept a specific invite code (e.g. NXR-4K9P) and connect immediately.",
    )
    parser.add_argument(
        "--auto-accept",
        action="store_true",
        help="Automatically accept incoming invites (for unattended test devices).",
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
        "--invite-port",
        type=int,
        default=INVITE_PORT,
        help="UDP invite push listener port (default 8479).",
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

    # Mode 1: Direct join using master join token (dmj_...)
    token = args.token.strip()
    if token:
        coordinator_url = _pick_coordinator(
            args.coordinator, args.discovery_port, args.http_port, args.timeout
        )
        return _launch_agent(
            coordinator_url=coordinator_url,
            token=token,
            node_name=args.name,
            tags=args.tags,
            engine_choice=args.engine,
        )

    # Mode 2: Accept a specific invite code (zero master token required!)
    if args.code:
        coordinator_url = _pick_coordinator(
            args.coordinator, args.discovery_port, args.http_port, args.timeout
        )
        reply = _respond_invite(coordinator_url, args.code.strip(), "accept", socket.gethostname())
        ticket = reply.get("registration_token")
        if not ticket:
            sys.exit("Invite was accepted but the server did not issue a registration ticket.")
        return _launch_agent(
            coordinator_url=coordinator_url,
            token=str(ticket),
            node_name=args.name,
            tags=args.tags,
            engine_choice=args.engine,
        )

    # Mode 3 (default): Announce presence and wait for an invite sent from the central server
    try:
        coordinator_url, ticket = _wait_for_invite(args)
    except KeyboardInterrupt:
        print("\nStopped listening for invites.")
        return 0
    return _launch_agent(
        coordinator_url=coordinator_url,
        token=ticket,
        node_name=args.name,
        tags=args.tags,
        engine_choice=args.engine,
    )


if __name__ == "__main__":
    raise SystemExit(main())
