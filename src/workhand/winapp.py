"""Installed-app helpers: where the executables are, start-with-Windows, Claude Desktop setup."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Workhand"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    return Path(sys.executable).resolve().parent


def gui_command(*args: str) -> list[str]:
    """Command that starts the windowed Workhand app (no console window)."""
    if frozen():
        gui = install_dir() / "Workhand.exe"
        return [str(gui if gui.exists() else sys.executable), *args]
    pyw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pyw if pyw.exists() else sys.executable), "-m", "workhand", *args]


def stdio_command() -> tuple[str, list[str]]:
    """How AI desktop apps should start Workhand in stdio mode (console exe)."""
    if frozen():
        cli = install_dir() / "workhand-cli.exe"
        return str(cli if cli.exists() else sys.executable), ["stdio"]
    return sys.executable, ["-m", "workhand", "stdio"]


# ------------------------------------------------------------------ autostart

def autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    import subprocess
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(gui_command("app", "--no-open")))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass
    return autostart_enabled()


# ------------------------------------------------------------------ Claude Desktop

def claude_config_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "Claude" / "claude_desktop_config.json"


def add_to_claude_desktop() -> str:
    p = claude_config_path()
    data = {}
    if p.exists():
        backup = p.with_name(f"claude_desktop_config.backup-{time.strftime('%Y%m%d-%H%M%S')}.json")
        shutil.copy2(p, backup)
        try:
            data = json.loads(p.read_text(encoding="utf-8") or "{}")
        except json.JSONDecodeError:
            raise ValueError(f"Claude's config file is not valid JSON. Fix it first (a backup was saved as {backup.name}).")
    cmd, args = stdio_command()
    data.setdefault("mcpServers", {})["workhand"] = {"command": cmd, "args": args}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return "Added to Claude Desktop. Fully quit Claude Desktop (tray icon → Quit) and open it again."
