"""Apps and windows: list, launch, focus, minimize/maximize/close."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess

from mcp.server.fastmcp import Context

from .. import config, win
from ..approval import broker, clean
from ..policy import Risk, Verdict, classify_path


def _visible_windows(cfg: dict) -> list[dict]:
    out = []
    for w in win.list_windows():
        if win.is_protected_title(w["title"], cfg.get("screen_blackout_titles", [])):
            w = dict(w, title="[hidden by Workhand]", protected=True)
        out.append(w)
    return out


def _find_window(cfg: dict, handle: int = 0, title: str = "") -> dict:
    wins = win.list_windows()
    if handle:
        m = [w for w in wins if w["handle"] == handle]
    else:
        t = title.lower()
        m = [w for w in wins if t in w["title"].lower()]
    if not m:
        raise ValueError("No matching window. Call list_windows first.")
    w = m[0]
    if win.is_protected_title(w["title"], cfg.get("screen_blackout_titles", [])):
        raise PermissionError("That window is protected by Workhand and cannot be controlled.")
    return w


def register(mcp) -> None:
    @mcp.tool()
    async def list_windows(ctx: Context = None) -> list[dict]:
        """List open windows with their handle, title, app (process) and screen rectangle."""
        cfg = config.load()
        await broker.check(ctx, "list_windows", "", Verdict(Risk.GREEN, ["read-only"]), "List open windows")
        return clean(_visible_windows(cfg))

    @mcp.tool()
    async def list_installed_apps(filter: str = "", ctx: Context = None) -> list[dict]:
        """List apps from the Start menu (name + app id). Use launch_app with the name or app_id."""
        await broker.check(ctx, "list_installed_apps", "", Verdict(Risk.GREEN, ["read-only"]), "List installed apps")
        win.require_windows()

        def _q():
            r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                               capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.stdout.decode("utf-8", errors="replace")
        data = json.loads(await asyncio.to_thread(_q) or "[]")
        data = data if isinstance(data, list) else [data]
        f = filter.lower()
        return [{"name": a["Name"], "app_id": a["AppID"]} for a in data if f in a["Name"].lower()][:300]

    @mcp.tool()
    async def launch_app(name_or_path: str, arguments: str = "", app_id: str = "", ctx: Context = None) -> str:
        """Start an app: a Start-menu name (e.g. "Notepad", "Photoshop"), an app_id from list_installed_apps,
        or a full path to a program."""
        cfg = config.load()
        win.require_windows()
        target = app_id or name_or_path
        is_path = os.path.sep in name_or_path or "/" in name_or_path or name_or_path.lower().endswith((".exe", ".bat", ".cmd", ".ps1", ".msi"))
        if is_path and not app_id:
            v = classify_path(name_or_path, "execute", cfg)
        else:
            v = Verdict(Risk.YELLOW, ["starts an app"])
        if arguments:
            v.raise_to(Risk.YELLOW, f"with arguments: {arguments}")
        await broker.check(ctx, "launch_app", target, v, f"Start app: {target} {arguments}".strip(), group="apps")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if app_id:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=flags)
        elif is_path:
            subprocess.Popen(f'"{os.path.expanduser(name_or_path)}" {arguments}', creationflags=0)
        else:
            # Resolve a Start-menu name to its AppID, fall back to `start`.
            r = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                f"(Get-StartApps | Where-Object {{ $_.Name -like '*{name_or_path.replace(chr(39), '')}*' }} | Select-Object -First 1).AppID"],
                               capture_output=True, creationflags=flags)
            aid = r.stdout.decode(errors="replace").strip()
            if aid:
                subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{aid}"], creationflags=flags)
            else:
                subprocess.Popen(["cmd.exe", "/c", "start", "", name_or_path, *arguments.split()], creationflags=flags)
        await asyncio.sleep(1.5)
        return f"Started {target}. Call list_windows to find its window."

    @mcp.tool()
    async def focus_window(handle: int = 0, title: str = "", ctx: Context = None) -> str:
        """Bring a window to the front, by handle or part of its title."""
        cfg = config.load()
        w = _find_window(cfg, handle, title)
        await broker.check(ctx, "focus_window", w["title"], Verdict(Risk.YELLOW, ["switches window"]),
                           f"Focus window: {w['title']}", group="ui")
        win.focus_window(w["handle"])
        return f"Focused: {w['title']}"

    @mcp.tool()
    async def window_action(action: str, handle: int = 0, title: str = "", ctx: Context = None) -> str:
        """minimize | maximize | restore | close a window."""
        cfg = config.load()
        w = _find_window(cfg, handle, title)
        v = Verdict(Risk.YELLOW, [f"{action} window"])
        if action == "close":
            v.raise_to(Risk.YELLOW, "the app may ask to save unsaved work")
        await broker.check(ctx, "window_action", f"{action}:{w['title']}", v, f"{action.title()} window: {w['title']}", group="ui")
        win.window_action(w["handle"], action)
        return f"{action} done: {w['title']}"
