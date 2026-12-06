"""Thin, dependency-free wrapper around the `adb` command-line tool.

Everything ControlMyPhone AI does goes through this module, so it is the one place
that knows how to find adb on Windows / macOS / Linux and how to run it.
"""
from __future__ import annotations

import glob
import os
import platform
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TIMEOUT = 30


class AdbError(RuntimeError):
    """Raised when adb is missing or a command fails."""


def bridge_home() -> Path:
    return Path(os.environ.get("CONTROLMYPHONE_HOME", Path.home() / ".controlmyphone"))


def bundled_adb_path() -> Path:
    """Where `controlmyphone setup` downloads platform-tools to."""
    exe = "adb.exe" if platform.system() == "Windows" else "adb"
    return bridge_home() / "platform-tools" / exe


def _candidate_paths() -> list[str]:
    """Common places adb lives, checked in order after PATH."""
    home = Path.home()
    exe = "adb.exe" if platform.system() == "Windows" else "adb"
    patterns: list[str] = [str(bundled_adb_path())]
    if platform.system() == "Windows":
        local = os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local"))
        patterns += [
            f"{local}\\Android\\Sdk\\platform-tools\\{exe}",
            f"C:\\platform-tools\\{exe}",
            f"C:\\Android\\platform-tools\\{exe}",
            f"{home}\\platform-tools\\{exe}",
            f"{home}\\Downloads\\platform-tools\\{exe}",
            f"{home}\\Downloads\\platform-tools*\\platform-tools\\{exe}",
            # scrcpy ships its own adb.exe - very common on Windows
            f"{home}\\Documents\\scrcpy*\\{exe}",
            f"{home}\\Documents\\*\\scrcpy*\\{exe}",
            f"{home}\\Documents\\*\\*\\scrcpy*\\{exe}",
            f"{home}\\Downloads\\scrcpy*\\{exe}",
            f"{home}\\Desktop\\scrcpy*\\{exe}",
            f"{home}\\scrcpy*\\{exe}",
            f"C:\\scrcpy*\\{exe}",
            f"{local}\\Microsoft\\WinGet\\Packages\\*\\{exe}",
            f"{local}\\Microsoft\\WinGet\\Packages\\*\\*\\{exe}",
        ]
    elif platform.system() == "Darwin":
        patterns += [
            f"{home}/Library/Android/sdk/platform-tools/{exe}",
            "/opt/homebrew/bin/adb",
            "/usr/local/bin/adb",
        ]
    else:
        patterns += [
            f"{home}/Android/Sdk/platform-tools/{exe}",
            f"{home}/platform-tools/{exe}",
            "/usr/bin/adb",
            "/usr/local/bin/adb",
        ]
    found: list[str] = []
    for pattern in patterns:
        for match in sorted(glob.glob(pattern)):
            if os.path.isfile(match):
                found.append(match)
    return found


def find_adb() -> str:
    """Return the path of adb, or raise AdbError with setup help."""
    for var in ("CONTROLMYPHONE_ADB", "ADB_PATH"):
        value = os.environ.get(var)
        if value:
            if os.path.isfile(value):
                return value
            raise AdbError(f"{var} is set to '{value}', but that file does not exist.")
    on_path = shutil.which("adb")
    if on_path:
        return on_path
    candidates = _candidate_paths()
    if candidates:
        return candidates[0]
    raise AdbError(
        "adb was not found. Install Android platform-tools "
        "(https://developer.android.com/tools/releases/platform-tools) or scrcpy, "
        "then either add it to PATH or set CONTROLMYPHONE_ADB to the full path of adb."
    )


@dataclass
class DeviceEntry:
    serial: str
    state: str
    model: str = ""
    transport: str = "usb"

    @property
    def online(self) -> bool:
        return self.state == "device"

    def describe(self) -> str:
        label = self.model or "unknown model"
        hint = {
            "unauthorized": " - unlock the phone and tap Allow on the USB debugging popup",
            "offline": " - reconnect the cable or restart adb",
            "no permissions": " - fix USB permissions (udev rules on Linux)",
        }.get(self.state, "")
        return f"{self.serial} [{self.transport}] {label}: {self.state}{hint}"


def parse_devices(output: str) -> list[DeviceEntry]:
    devices: list[DeviceEntry] = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        # state can be two words: "no permissions"
        rest = parts[1:]
        if rest[0] == "no" and len(rest) > 1 and rest[1].startswith("permissions"):
            state, extras = "no permissions", rest[2:]
        else:
            state, extras = rest[0], rest[1:]
        model = ""
        for item in extras:
            if item.startswith("model:"):
                model = item.split(":", 1)[1].replace("_", " ")
        transport = "wifi" if (":" in serial or "._adb-tls-connect." in serial) else "usb"
        if serial.startswith("emulator-"):
            transport = "emulator"
        devices.append(DeviceEntry(serial, state, model, transport))
    return devices


class Adb:
    """Runs adb commands, optionally pinned to one device serial."""

    def __init__(self, path: str | None = None, serial: str | None = None,
                 timeout: int = DEFAULT_TIMEOUT) -> None:
        self.path = path or find_adb()
        self.serial = serial
        self.timeout = timeout

    def _base(self, use_serial: bool) -> list[str]:
        cmd = [self.path]
        if use_serial and self.serial:
            cmd += ["-s", self.serial]
        return cmd

    def run(self, args: list[str], *, binary: bool = False, timeout: int | None = None,
            use_serial: bool = True, check: bool = True) -> str | bytes:
        cmd = self._base(use_serial) + args
        kwargs = {}
        if platform.system() == "Windows":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout or self.timeout,
                                  stdin=subprocess.DEVNULL, **kwargs)
        except FileNotFoundError as exc:
            raise AdbError(f"Could not start adb at '{self.path}': {exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb {' '.join(args[:3])} timed out after {exc.timeout}s") from exc
        if check and proc.returncode != 0:
            err = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
            raise AdbError(f"adb {' '.join(args[:3])} failed: {err or 'exit code ' + str(proc.returncode)}")
        if binary:
            return proc.stdout
        return proc.stdout.decode("utf-8", "replace")

    def text(self, args: list[str], **kwargs) -> str:
        out = self.run(args, **kwargs)
        assert isinstance(out, str)
        return out

    def shell(self, command: str, **kwargs) -> str:
        """Run a command in the device shell (string is interpreted by /system/bin/sh)."""
        return self.text(["shell", command], **kwargs)

    def exec_out(self, command: str, **kwargs) -> bytes:
        out = self.run(["exec-out", command], binary=True, **kwargs)
        assert isinstance(out, bytes)
        return out

    def devices(self) -> list[DeviceEntry]:
        return parse_devices(self.text(["devices", "-l"], use_serial=False))

    def version(self) -> str:
        first = self.text(["version"], use_serial=False).splitlines()
        return first[0] if first else "unknown"
