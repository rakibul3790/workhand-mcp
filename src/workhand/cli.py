"""Command line:

  workhand            start the Workhand app (tray + dashboard + local HTTP + optional remote tunnel)
  workhand app        same as above
  workhand stdio      run as a local MCP server for desktop AI apps (Claude Desktop, Cursor, ...)
  workhand setup      add Workhand to Claude Desktop's config (backs up the old config first)
  workhand doctor     check that everything is installed correctly
  workhand key copy   copy the remote access key to the clipboard
  workhand key rotate make a new access key (old connector addresses stop working)
  workhand pause | resume
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

from . import __version__, audit, config, paths


from .winapp import add_to_claude_desktop, claude_config_path


# ------------------------------------------------------------------ modes

def run_stdio() -> None:
    from .approval import broker
    from .server import build
    from .ui.dashboard import Dashboard
    from .ui.tray import start_hotkey

    from .ui.overlay import start_overlay

    Dashboard("stdio").start()
    start_hotkey()
    start_overlay()
    broker.transport = "local"
    audit.log("started", mode="stdio", version=__version__)
    build().run("stdio")


def run_app(open_browser: bool = True) -> None:
    import uvicorn

    from .approval import broker
    from .remote.auth import KeyAuth
    from .remote.tunnel import RemoteManager
    from .server import build
    from .ui.dashboard import Dashboard
    from .ui.tray import run_tray, start_hotkey

    cfg = config.load()
    port = int(cfg["remote"].get("port", 8765))
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            # Already running: just open its dashboard (second click on the shortcut).
            try:
                url = json.loads(paths.runtime_file().read_text(encoding="utf-8"))["dashboard_url"]
                if open_browser:
                    import webbrowser
                    webbrowser.open(url)
            except Exception:
                print(f"Workhand is already running (port {port} busy). Check the tray icon.", file=sys.stderr)
            sys.exit(0)

    config.load_secrets()  # creates the access key on first run
    dash = Dashboard("app").start()
    mcp = build(http=True, port=port)
    http_app = KeyAuth(mcp.streamable_http_app())
    server = uvicorn.Server(uvicorn.Config(http_app, host="127.0.0.1", port=port, log_level="warning",
                                           access_log=False, log_config=None))
    threading.Thread(target=server.run, name="workhand-http", daemon=True).start()

    remote = RemoteManager(port)
    dash.remote, dash.http_port = remote, port
    paths.runtime_file().write_text(json.dumps({"dashboard_url": dash.url("/"), "pid": os.getpid()}), encoding="utf-8")
    broker.transport = "local-http"
    audit.log("started", mode="app", version=__version__)
    if cfg["remote"].get("start_with_app"):
        remote.start()
    start_hotkey()
    from .ui.overlay import start_overlay
    start_overlay()
    print(f"Workhand {__version__} running. Dashboard: http://127.0.0.1:{dash.port}/  (open it from the tray icon)")
    if open_browser:
        dash.open_dashboard()

    def quit_all():
        remote.stop()
        try:
            paths.runtime_file().unlink()
        except OSError:
            pass
        os._exit(0)

    try:
        run_tray(dash, remote, on_quit=quit_all)
    except ImportError:
        print("Tray not available on this system; press Ctrl+C to quit.")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            quit_all()


# ------------------------------------------------------------------ setup / doctor

def setup_claude() -> None:
    try:
        print(add_to_claude_desktop())
    except ValueError as e:
        print(e)
        sys.exit(1)


def doctor() -> None:
    ok = lambda b: "OK " if b else "-- "
    print(f"Workhand {__version__} · Python {sys.version.split()[0]} · {sys.platform}")
    print(ok(sys.platform == "win32") + "Windows 10/11")
    print(ok(sys.version_info >= (3, 10)) + "Python 3.10+")
    for mod, what in [("mcp", "MCP SDK"), ("pyautogui", "mouse/keyboard"), ("pywinauto", "UI Automation"),
                      ("win32gui", "window control (pywin32)"), ("mss", "screenshots"), ("webview", "approval popup (pywebview)"),
                      ("pystray", "tray icon"), ("pynput", "kill-switch hotkey"), ("winsdk", "OCR"), ("pycaw", "volume"),
                      ("send2trash", "Recycle Bin"), ("pyperclip", "clipboard")]:
        try:
            __import__(mod)
            print(ok(True) + what)
        except Exception:
            print(ok(False) + f"{what}  (pip install the '{mod}' package)")
    from .remote.tunnel import CF_CANDIDATES, _find
    print(ok(bool(_find("cloudflared", CF_CANDIDATES))) + "cloudflared (remote, Cloudflare)  winget install Cloudflare.cloudflared")
    print(ok(bool(_find("ngrok"))) + "ngrok (remote, optional)  winget install ngrok.ngrok")
    print(ok(claude_config_path().exists()) + f"Claude Desktop config at {claude_config_path()}")
    print(f"Data folder: {paths.data_dir()}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="workhand", description="Workhand - safety-first PC control for any MCP AI")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("app", help="start the Workhand app (default)")
    a.add_argument("--no-open", action="store_true", help="don't open the dashboard in the browser")
    sub.add_parser("stdio", help="local MCP server for desktop AI apps")
    sub.add_parser("setup", help="add Workhand to Claude Desktop")
    sub.add_parser("doctor", help="check the installation")
    k = sub.add_parser("key", help="remote access key")
    k.add_argument("action", choices=["copy", "rotate"])
    sub.add_parser("pause", help="kill switch: refuse every AI action")
    sub.add_parser("resume", help="allow AI actions again")
    sub.add_parser("popup", help=argparse.SUPPRESS)
    ns = ap.parse_args(argv)

    if ns.cmd in (None, "app"):
        run_app(open_browser=not getattr(ns, "no_open", False))
    elif ns.cmd == "stdio":
        run_stdio()
    elif ns.cmd == "setup":
        setup_claude()
    elif ns.cmd == "doctor":
        doctor()
    elif ns.cmd == "key":
        if ns.action == "rotate":
            config.rotate_access_key()
            audit.log("access_key_rotated", by="user (cli)")
            print("New access key made. Update your AI connectors (Dashboard → Remote → Show connector address).")
        import pyperclip
        pyperclip.copy(config.load_secrets()["access_key"])
        print("Access key copied to the clipboard. Paste it only into your AI's connector settings.")
    elif ns.cmd in ("pause", "resume"):
        from .approval import broker
        broker.set_paused(ns.cmd == "pause")
        print("Workhand is " + ("PAUSED" if ns.cmd == "pause" else "active"))
    elif ns.cmd == "popup":
        from .ui.popup import main as popup_main
        popup_main()


if __name__ == "__main__":
    main()
