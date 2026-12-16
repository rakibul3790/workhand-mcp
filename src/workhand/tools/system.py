"""System: info, processes, volume, brightness, Wi-Fi, power, software install."""

from __future__ import annotations

import asyncio
import platform
import subprocess
import time

import psutil
from mcp.server.fastmcp import Context

from .. import win
from ..approval import broker, clean
from ..policy import Risk, Verdict

SYSTEM_PROCS = {"system", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
                "svchost.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "msmpeng.exe", "registry", "memcompression"}


def _ps(cmd: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True,
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def register(mcp) -> None:
    @mcp.tool()
    async def system_info(ctx: Context = None) -> dict:
        """OS, CPU, memory, disks, battery and uptime."""
        await broker.check(ctx, "system_info", "", Verdict(Risk.GREEN, ["read-only"]), "Read system info")
        vm = psutil.virtual_memory()
        disks = []
        for p in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(p.mountpoint)
                disks.append({"drive": p.device, "total_gb": round(u.total / 2**30, 1), "free_gb": round(u.free / 2**30, 1), "used_pct": u.percent})
            except (PermissionError, OSError):
                pass
        bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        return {
            "os": f"{platform.system()} {platform.release()} ({platform.version()})",
            "machine": platform.node(), "cpu": platform.processor(), "cores": psutil.cpu_count(),
            "cpu_pct": psutil.cpu_percent(interval=0.5),
            "ram_gb": round(vm.total / 2**30, 1), "ram_used_pct": vm.percent, "disks": disks,
            "battery": {"pct": bat.percent, "plugged_in": bat.power_plugged} if bat else None,
            "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
        }

    @mcp.tool()
    async def list_processes(sort_by: str = "memory", limit: int = 40, name_filter: str = "", ctx: Context = None) -> list[dict]:
        """Running programs, sorted by memory or cpu."""
        await broker.check(ctx, "list_processes", "", Verdict(Risk.GREEN, ["read-only"]), "List running programs")
        procs = []
        for p in psutil.process_iter(["pid", "name", "memory_info", "cpu_percent"]):
            try:
                if name_filter and name_filter.lower() not in (p.info["name"] or "").lower():
                    continue
                procs.append({"pid": p.info["pid"], "name": p.info["name"],
                              "memory_mb": round((p.info["memory_info"].rss if p.info["memory_info"] else 0) / 2**20, 1),
                              "cpu_pct": p.info["cpu_percent"]})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        key = "cpu_pct" if sort_by == "cpu" else "memory_mb"
        return sorted(procs, key=lambda x: x[key] or 0, reverse=True)[:limit]

    @mcp.tool()
    async def kill_process(pid: int = 0, name: str = "", ctx: Context = None) -> str:
        """Force-close a program by pid or name. Unsaved work in it is lost."""
        targets = []
        for p in psutil.process_iter(["pid", "name"]):
            if (pid and p.info["pid"] == pid) or (name and (p.info["name"] or "").lower() == name.lower()):
                targets.append(p)
        if not targets:
            return "No matching process."
        names = sorted({(t.info["name"] or "?") for t in targets})
        v = Verdict(Risk.RED, ["force-closes a program (unsaved work is lost)"])
        if any(n.lower() in SYSTEM_PROCS for n in names):
            v.raise_to(Risk.CRITICAL, "Windows system process - can crash or log out the PC")
        await broker.check(ctx, "kill_process", ",".join(names), v, f"Force-close {', '.join(names)} ({len(targets)} process)")
        for t in targets:
            try:
                t.kill()
            except psutil.Error:
                pass
        return f"Closed {len(targets)} process(es): {', '.join(names)}"

    @mcp.tool()
    async def set_volume(percent: int | None = None, mute: bool | None = None, ctx: Context = None) -> str:
        """Set speaker volume (0-100) and/or mute."""
        win.require_windows()
        await broker.check(ctx, "set_volume", "", Verdict(Risk.YELLOW, ["changes volume"]), f"Set volume {percent}% mute={mute}", group="settings")
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        spk = AudioUtilities.GetSpeakers()
        try:
            vol = spk.EndpointVolume  # pycaw >= 2024
        except AttributeError:
            from ctypes import POINTER, cast

            from comtypes import CLSCTX_ALL
            vol = cast(spk.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))
        if percent is not None:
            vol.SetMasterVolumeLevelScalar(max(0, min(percent, 100)) / 100, None)
        if mute is not None:
            vol.SetMute(1 if mute else 0, None)
        return f"Volume {round(vol.GetMasterVolumeLevelScalar() * 100)}%, muted={bool(vol.GetMute())}"

    @mcp.tool()
    async def set_brightness(percent: int, ctx: Context = None) -> str:
        """Set screen brightness (laptop / built-in screens)."""
        win.require_windows()
        await broker.check(ctx, "set_brightness", "", Verdict(Risk.YELLOW, ["changes brightness"]), f"Set brightness {percent}%", group="settings")
        r = await asyncio.to_thread(_ps, f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{max(0, min(percent, 100))})")
        return "Brightness set" if r.returncode == 0 else "This screen does not support software brightness (external monitors usually don't)."

    @mcp.tool()
    async def wifi(action: str = "list", network: str = "", ctx: Context = None) -> dict:
        """Wi-Fi: action=list (nearby networks + current), connect (to a SAVED network by name), disconnect."""
        win.require_windows()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if action == "list":
            await broker.check(ctx, "wifi", "list", Verdict(Risk.GREEN, ["read-only"]), "List Wi-Fi networks")
            cur = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, creationflags=flags).stdout.decode(errors="replace")
            nets = subprocess.run(["netsh", "wlan", "show", "networks"], capture_output=True, creationflags=flags).stdout.decode(errors="replace")
            return clean({"current": cur[:3000], "nearby": nets[:6000]})
        if action in ("connect", "disconnect"):
            await broker.check(ctx, "wifi", f"{action}:{network}", Verdict(Risk.RED, ["changes your network connection"]),
                               f"Wi-Fi {action} {network}".strip())
            cmd = ["netsh", "wlan", "connect", f"name={network}"] if action == "connect" else ["netsh", "wlan", "disconnect"]
            r = subprocess.run(cmd, capture_output=True, creationflags=flags)
            return {"ok": r.returncode == 0, "output": r.stdout.decode(errors="replace")[:1000]}
        return {"error": "action must be list, connect or disconnect"}

    @mcp.tool()
    async def power(action: str, ctx: Context = None) -> str:
        """lock | sleep | restart | shutdown | sign_out. Restart/shutdown wait 30s (cancel with: shutdown /a)."""
        win.require_windows()
        cmds = {
            "lock": (["rundll32.exe", "user32.dll,LockWorkStation"], Risk.YELLOW),
            "sleep": (["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], Risk.RED),
            "restart": (["shutdown", "/r", "/t", "30"], Risk.CRITICAL),
            "shutdown": (["shutdown", "/s", "/t", "30"], Risk.CRITICAL),
            "sign_out": (["shutdown", "/l"], Risk.CRITICAL),
        }
        if action not in cmds:
            return "action must be lock, sleep, restart, shutdown or sign_out"
        cmd, risk = cmds[action]
        await broker.check(ctx, "power", action, Verdict(risk, [f"{action} the PC (unsaved work may be lost)"]), f"PC: {action}")
        subprocess.Popen(cmd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"{action} started"

    @mcp.tool()
    async def install_app(package_id: str, uninstall: bool = False, ctx: Context = None) -> dict:
        """Install or uninstall software with winget (e.g. "Mozilla.Firefox", "Python.Python.3.12").
        Find ids with run_command("winget search <name>")."""
        win.require_windows()
        verb = "uninstall" if uninstall else "install"
        await broker.check(ctx, "install_app", f"{verb}:{package_id}", Verdict(Risk.RED, [f"{verb}s software",
                           "accepts the package's license terms on your behalf"]),
                           f"{verb.title()} {package_id} with winget")
        args = ["winget", verb, "--id", package_id, "-e", "--silent", "--accept-source-agreements"]
        if not uninstall:
            args.append("--accept-package-agreements")
        r = await asyncio.to_thread(subprocess.run, args, capture_output=True, timeout=1800,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return clean({"exit_code": r.returncode, "output": r.stdout.decode(errors="replace")[-4000:]})
