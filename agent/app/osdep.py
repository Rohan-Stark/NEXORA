"""Every operating-system-specific behaviour of the agent lives in this module (agent skill, rule 1)."""

import contextlib
import importlib
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from nexora_agent.exceptions import UnsupportedPlatform

OsName = Literal["windows", "linux", "macos"]
ArchName = Literal["x86_64", "arm64"]
CommandRunner = Callable[[Sequence[str], float], str]

_OS_BY_SYSTEM: dict[str, OsName] = {"Windows": "windows", "Linux": "linux", "Darwin": "macos"}
_ARCH_BY_MACHINE: dict[str, ArchName] = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "arm64": "arm64",
    "aarch64": "arm64",
}
_PCI_VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}


def current_platform() -> str:
    """`sys.platform`, read through a function so type checkers keep every branch reachable."""
    return sys.platform


def run_command(args: Sequence[str], timeout: float) -> str:
    """Run a diagnostic tool without a shell and return stdout; raises on failure or timeout."""
    completed = subprocess.run(  # noqa: S603 - no shell, arguments are fixed by the callers
        list(args), capture_output=True, text=True, timeout=timeout, check=True, encoding="utf-8"
    )
    return completed.stdout


def os_name(system: str) -> OsName:
    try:
        return _OS_BY_SYSTEM[system]
    except KeyError:
        raise UnsupportedPlatform(
            f"operating system '{system}' is not supported", system=system
        ) from None


def arch_name(machine: str) -> ArchName:
    try:
        return _ARCH_BY_MACHINE[machine.lower()]
    except KeyError:
        raise UnsupportedPlatform(
            f"architecture '{machine}' is not supported", machine=machine
        ) from None


def default_state_dir(env: dict[str, str] | None = None, platform: str | None = None) -> Path:
    env = dict(os.environ) if env is None else env
    platform = platform or current_platform()
    home = Path(env.get("USERPROFILE") or env.get("HOME") or Path.home())
    if platform == "win32":
        base = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return base / "Nexora" / "agent"
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Nexora" / "agent"
    base = Path(env.get("XDG_STATE_HOME") or home / ".local" / "state")
    return base / "nexora-agent"


def restrict_to_owner(path: Path) -> None:
    """Make a state file readable by its owner only where the OS supports POSIX modes."""
    if current_platform() != "win32":
        with contextlib.suppress(OSError):
            path.chmod(0o600)


def spawn_options() -> dict[str, Any]:
    """Options that put a child in its own process group so its whole tree can be signalled."""
    if current_platform() == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def read_machine_id() -> str | None:
    """The operating system's stable machine identifier, or None when it cannot be read."""
    try:
        if current_platform() == "win32":
            return _windows_registry_value(r"SOFTWARE\Microsoft\Cryptography", "MachineGuid")
        if current_platform() == "darwin":
            output = run_command(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], 5.0)
            match = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', output)
            return match.group(1) if match else None
        for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            text = Path(candidate).read_text(encoding="ascii").strip()
            if text:
                return text
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def read_cpu_model() -> str | None:
    try:
        if current_platform() == "win32":
            return _windows_registry_value(
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString"
            )
        if current_platform() == "darwin":
            return run_command(["sysctl", "-n", "machdep.cpu.brand_string"], 5.0).strip() or None
        for line in (
            Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines()
        ):
            key, _, value = line.partition(":")
            if key.strip().lower() in ("model name", "hardware", "cpu model", "processor") and (
                value.strip() and not value.strip().isdigit()
            ):
                return value.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _windows_registry_value(key_path: str, name: str) -> str | None:
    winreg = importlib.import_module("winreg")
    flags = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, 0, flags) as key:
        value, _ = winreg.QueryValueEx(key, name)
    text = str(value).strip()
    return text or None


def list_display_adapters(runner: CommandRunner = run_command) -> list[str]:
    """Names of display adapters the OS reports; raises OSError or SubprocessError when a probe fails."""
    if current_platform() == "win32":
        output = runner(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
            ],
            15.0,
        )
        return [line.strip() for line in output.splitlines() if line.strip()]
    if current_platform() == "darwin":
        output = runner(["system_profiler", "SPDisplaysDataType"], 15.0)
        return [
            match.group(1).strip()
            for match in re.finditer(r"Chipset Model:\s*(.+)", output)
            if match.group(1).strip()
        ]
    names: list[str] = []
    for vendor_file in sorted(Path("/sys/class/drm").glob("card[0-9]*/device/vendor")):
        vendor = vendor_file.read_text(encoding="ascii").strip().lower()
        names.append(_PCI_VENDORS.get(vendor, f"PCI vendor {vendor}") + " display adapter")
    return names
