"""Run PowerShell / CMD commands, with risk checks and redacted output."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys

from mcp.server.fastmcp import Context

from .. import config
from ..approval import broker, clean
from ..policy import classify_path, classify_shell

MAX_OUT = 60_000
_bg: dict[int, subprocess.Popen] = {}


def _argv(command: str, shell: str) -> list[str]:
    if sys.platform != "win32":
        return ["/bin/sh", "-c", command]
    if shell == "cmd":
        return ["cmd.exe", "/d", "/s", "/c", command]
    pre = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; "
    return ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", pre + command]


def _flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def register(mcp) -> None:
    @mcp.tool()
    async def run_command(command: str, shell: str = "powershell", cwd: str = "", timeout_sec: int = 120,
                          background: bool = False, ctx: Context = None) -> dict:
        """Run a PowerShell (default) or cmd command and return its output.
        Read-only commands run immediately; anything that changes the PC asks the user first.
        Set background=true for long-running things like dev servers (returns a pid; stop it with stop_background)."""
        cfg = config.load()
        v = classify_shell(command, cfg)
        workdir = os.path.expanduser(cwd) if cwd else os.path.expanduser("~")
        if cwd:
            v.merge(classify_path(workdir, "list", cfg))
        await broker.check(ctx, "run_command", command, v, f"Run {shell}: {command[:200]}",
                           f"Shell: {shell}\nFolder: {workdir}\n\n{command}")
        argv = _argv(command, shell)
        if background:
            proc = subprocess.Popen(argv, cwd=workdir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, creationflags=_flags())
            _bg[proc.pid] = proc
            return {"started": True, "pid": proc.pid, "note": "Running in background. Use stop_background to end it."}

        def _run():
            return subprocess.run(argv, cwd=workdir, capture_output=True, timeout=max(1, min(timeout_sec, 1800)),
                                  stdin=subprocess.DEVNULL, creationflags=_flags())
        try:
            r = await asyncio.to_thread(_run)
        except subprocess.TimeoutExpired:
            return {"exit_code": None, "error": f"Timed out after {timeout_sec}s. Use background=true for long tasks."}
        out = r.stdout.decode("utf-8", errors="replace")
        err = r.stderr.decode("utf-8", errors="replace")
        return clean({"exit_code": r.returncode, "stdout": out[-MAX_OUT:], "stderr": err[-MAX_OUT // 4:],
                      "truncated": len(out) > MAX_OUT})

    @mcp.tool()
    async def stop_background(pid: int, ctx: Context = None) -> str:
        """Stop a background command that Workhand started."""
        proc = _bg.get(pid)
        if not proc:
            return "Workhand did not start that process (use kill_process for others)."
        from ..policy import Risk, Verdict
        await broker.check(ctx, "stop_background", str(pid), Verdict(Risk.YELLOW, ["stops a background command"]),
                           f"Stop background command (pid {pid})")
        proc.terminate()
        _bg.pop(pid, None)
        return f"Stopped {pid}"
