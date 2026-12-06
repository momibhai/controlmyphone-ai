"""One-click helpers used by the setup wizard: get adb, and register Phone
Bridge with AI apps (Claude Desktop, Claude Code, Cursor)."""
from __future__ import annotations

import io
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

from .adb import bridge_home, bundled_adb_path

PLATFORM_TOOLS = {
    "Windows": "https://dl.google.com/android/repository/platform-tools-latest-windows.zip",
    "Darwin": "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip",
    "Linux": "https://dl.google.com/android/repository/platform-tools-latest-linux.zip",
}


def download_adb(timeout: int = 120) -> str:
    """Download Google's official platform-tools (adb) into ~/.controlmyphone."""
    url = PLATFORM_TOOLS.get(platform.system())
    if not url:
        raise RuntimeError(f"No adb download for {platform.system()}")
    req = urllib.request.Request(url, headers={"User-Agent": "controlmyphone-setup"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URL
        data = resp.read()
    target = bridge_home()
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        zf.extractall(target)  # creates target/platform-tools/...
    adb = bundled_adb_path()
    if not adb.exists():
        raise RuntimeError("Downloaded platform-tools but adb was not inside the zip.")
    if os.name != "nt":
        adb.chmod(adb.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return str(adb)


def is_frozen() -> bool:
    """True when running as the one-file ControlMyPhone app (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def stable_app_path() -> Path:
    """Where the one-file app keeps a copy of itself, so AI apps keep working
    even if the user deletes the download from the Downloads folder."""
    return bridge_home() / "app" / Path(sys.executable).name


def ensure_stable_copy() -> Path:
    src = Path(sys.executable).resolve()
    dst = stable_app_path()
    try:
        if src == dst.resolve():
            return dst
    except OSError:
        pass
    if not dst.exists() or dst.stat().st_size != src.stat().st_size \
            or dst.stat().st_mtime < src.stat().st_mtime:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".new")
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    return dst


def server_command() -> dict:
    """The exact command AI apps should run: the ControlMyPhone app itself, or
    this Python (so venvs work)."""
    if is_frozen():
        try:
            exe = ensure_stable_copy()
        except OSError:
            exe = Path(sys.executable)
        return {"command": str(exe), "args": ["serve"]}
    return {"command": sys.executable, "args": ["-m", "controlmyphone"]}


def claude_desktop_config_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        # Microsoft Store build of Claude keeps its config in a package folder
        store = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
        if store.exists():
            for pkg in store.glob("Claude_*"):
                cand = pkg / "LocalCache" / "Roaming" / "Claude"
                if cand.exists():
                    return cand / "claude_desktop_config.json"
        return base / "Claude" / "claude_desktop_config.json"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    return Path.home() / ".config" / "Claude" / "claude_desktop_config.json"


def _merge_mcp_config(path: Path, name: str = "controlmyphone", extra_env: dict | None = None) -> str:
    """Add/replace our entry in an MCP JSON config, keeping everything else.
    Makes a timestamped backup first."""
    data: dict = {}
    if path.exists():
        raw = path.read_text(encoding="utf-8").strip()
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"{path} is not valid JSON ({exc}). Fix or delete it, then retry.") from exc
        backup = path.with_name(path.name + f".backup-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(path, backup)
    if not isinstance(data, dict):
        raise RuntimeError(f"{path} has an unexpected format.")
    servers = data.setdefault("mcpServers", {})
    entry = server_command()
    if extra_env:
        entry["env"] = extra_env
    servers[name] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return str(path)


def _adb_env() -> dict:
    from .adb import AdbError, find_adb
    try:
        return {"CONTROLMYPHONE_ADB": find_adb()}
    except AdbError:
        return {}


def add_to_claude_desktop() -> str:
    path = _merge_mcp_config(claude_desktop_config_path(), extra_env=_adb_env())
    return f"Added to Claude Desktop ({path}). Fully quit Claude Desktop (tray icon > Quit) and open it again."


def add_to_cursor() -> str:
    path = _merge_mcp_config(Path.home() / ".cursor" / "mcp.json", extra_env=_adb_env())
    return f"Added to Cursor ({path}). Restart Cursor."


def claude_code_available() -> bool:
    return shutil.which("claude") is not None


def add_to_claude_code() -> str:
    claude = shutil.which("claude")
    if not claude:
        raise RuntimeError("Claude Code (the `claude` command) is not installed on this computer.")
    cmd = server_command()
    env_args = []
    for k, v in _adb_env().items():
        env_args += ["-e", f"{k}={v}"]
    subprocess.run([claude, "mcp", "remove", "controlmyphone", "-s", "user"],
                   capture_output=True, timeout=60)
    proc = subprocess.run([claude, "mcp", "add", "controlmyphone", "-s", "user", *env_args, "--",
                           cmd["command"], *cmd["args"]], capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or "claude mcp add failed")
    return "Added to Claude Code for all your projects. Start a new `claude` session."


def is_in_claude_desktop() -> bool:
    try:
        data = json.loads(claude_desktop_config_path().read_text(encoding="utf-8"))
        return "controlmyphone" in data.get("mcpServers", {})
    except (OSError, ValueError, AttributeError):
        return False
