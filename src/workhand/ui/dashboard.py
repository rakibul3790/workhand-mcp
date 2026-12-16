"""Local dashboard + approval pages. Bound to 127.0.0.1 only and never exposed through the tunnel.

Every API call needs the per-run UI token (cookie set when you open the link Workhand gives you).
The AI never sees this token, and its tools are blocked from reaching this port.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from .. import __version__, audit, backup, config, policy
from ..approval import broker

STATIC = Path(__file__).parent / "static"
EDITABLE_KEYS = {"visible_mode", "show_overlay", "allowed_roots", "locked_patterns", "unlocked_patterns", "system_paths", "blocked_domains",
                 "screen_blackout_titles", "approval_timeout_sec", "max_actions_per_minute", "theme"}
REMOTE_KEYS = {"provider", "public_hostname", "auto_off_minutes", "port", "start_with_app", "relay_url"}


def _free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


class Dashboard:
    def __init__(self, mode: str = "stdio") -> None:
        self.mode = mode  # "stdio" or "app"
        self.token = secrets.token_urlsafe(24)
        self.port = 0
        self.remote = None  # set to remote.tunnel.RemoteManager in app mode
        self.http_port = None
        self._server: uvicorn.Server | None = None

    # -------------------------------------------------------- auth
    def _ok(self, request: Request) -> bool:
        host = (request.headers.get("host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        origin = request.headers.get("origin")
        if origin and not origin.startswith((f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}")):
            return False
        supplied = request.cookies.get("wh_ui") or request.headers.get("x-workhand-ui") or request.query_params.get("t")
        return bool(supplied) and secrets.compare_digest(supplied, self.token)

    def _page(self, name: str):
        async def handler(request: Request):
            if not self._ok(request):
                return Response("Workhand: open the dashboard from the tray icon or the link Workhand printed.", 403)
            resp = FileResponse(STATIC / name, headers={"Cache-Control": "no-store"})
            resp.set_cookie("wh_ui", self.token, httponly=True, samesite="strict")
            return resp
        return handler

    def _api(self, fn):
        async def handler(request: Request):
            if not self._ok(request):
                return JSONResponse({"error": "forbidden"}, 403)
            try:
                return JSONResponse(await fn(request))
            except Exception as e:  # surface errors to the UI, never crash the server
                return JSONResponse({"error": str(e)}, 400)
        return handler

    # -------------------------------------------------------- api
    async def state(self, request: Request) -> dict:
        cfg = config.load()
        return {
            "version": __version__, "mode": self.mode, "paused": broker.is_paused(),
            "pending": broker.list_pending(), "clients": list(broker.clients.values()),
            "remote": self.remote.status() if self.remote else {"available": False},
            "http_port": self.http_port, "theme": cfg.get("theme", "dark"), "platform": sys.platform,
            "visible_mode": bool(cfg.get("visible_mode", True)), "show_overlay": bool(cfg.get("show_overlay", True)),
            "autostart": self._autostart(),
        }

    @staticmethod
    def _autostart() -> bool:
        from ..winapp import autostart_enabled
        return autostart_enabled()

    async def prefs(self, request: Request) -> dict:
        from ..winapp import set_autostart
        body = await request.json()
        changes = {k: bool(body[k]) for k in ("visible_mode", "show_overlay") if k in body}
        if changes:
            config.update(**changes)
            audit.log("settings_changed", by="user", keys=sorted(changes), **changes)
        if "autostart" in body:
            set_autostart(bool(body["autostart"]))
        return {"ok": True}

    async def claude_desktop(self, request: Request) -> dict:
        from ..winapp import add_to_claude_desktop
        msg = add_to_claude_desktop()
        audit.log("claude_desktop_added", by="user")
        return {"message": msg}

    async def pending_one(self, request: Request) -> dict:
        req = broker.get(request.path_params["rid"])
        if not req:
            return {"gone": True}
        return {"gone": req.decision is not None, **req.public()}

    async def decide(self, request: Request) -> dict:
        body = await request.json()
        ok = broker.decide(body["id"], body["decision"])
        return {"ok": ok}

    async def activity(self, request: Request) -> dict:
        since = request.query_params.get("since")
        return {"items": audit.tail(300, float(since) if since else None)}

    async def undo_list(self, request: Request) -> dict:
        return {"items": backup.history(150)}

    async def undo_do(self, request: Request) -> dict:
        msg = backup.undo(request.path_params["oid"])
        audit.log("undo", by="user", op=request.path_params["oid"], result=msg)
        return {"result": msg}

    async def get_config(self, request: Request) -> dict:
        cfg = config.load()
        return {"config": {k: cfg[k] for k in EDITABLE_KEYS if k in cfg},
                "remote": {k: cfg["remote"].get(k) for k in REMOTE_KEYS}, "rules": cfg.get("rules", [])}

    async def set_config(self, request: Request) -> dict:
        body = await request.json()
        changes = {k: v for k, v in body.get("config", {}).items() if k in EDITABLE_KEYS}
        if "remote" in body:
            changes["remote"] = {k: v for k, v in body["remote"].items() if k in REMOTE_KEYS}
        config.update(**changes)
        audit.log("settings_changed", by="user", keys=sorted(changes))
        return {"ok": True}

    async def delete_rule(self, request: Request) -> dict:
        config.remove_rule(int(request.path_params["idx"]))
        audit.log("rule_removed", by="user")
        return {"ok": True}

    async def pause(self, request: Request) -> dict:
        broker.set_paused(True)
        broker.deny_all()
        return {"paused": True}

    async def resume(self, request: Request) -> dict:
        broker.set_paused(False)
        return {"paused": False}

    async def forget_session(self, request: Request) -> dict:
        broker.session_allow.clear()
        audit.log("session_allows_cleared", by="user")
        return {"ok": True}

    async def remote_action(self, request: Request) -> dict:
        if not self.remote:
            return {"error": "Remote mode runs in the Workhand app (start it with: workhand app)."}
        action = request.path_params["action"]
        body = await request.json() if request.method == "POST" else {}
        if action == "start":
            return self.remote.start()
        if action == "stop":
            return self.remote.stop()
        if action == "rotate-key":
            return self.remote.rotate_key()
        if action == "connection":
            return self.remote.connection_info()
        if action == "set-token":
            return self.remote.set_cloudflare_token(body.get("token", ""))
        return {"error": "unknown action"}

    # -------------------------------------------------------- lifecycle
    def app(self) -> Starlette:
        api = self._api
        routes = [
            Route("/", self._page("dashboard.html")),
            Route("/approve/{rid}", self._page("approve.html")),
            Route("/static/{name}", self._static),
            Route("/api/state", api(self.state)),
            Route("/api/pending/{rid}", api(self.pending_one)),
            Route("/api/decide", api(self.decide), methods=["POST"]),
            Route("/api/activity", api(self.activity)),
            Route("/api/undo", api(self.undo_list)),
            Route("/api/undo/{oid}", api(self.undo_do), methods=["POST"]),
            Route("/api/config", api(self.get_config)),
            Route("/api/config", api(self.set_config), methods=["POST"]),
            Route("/api/rules/{idx:int}", api(self.delete_rule), methods=["DELETE"]),
            Route("/api/pause", api(self.pause), methods=["POST"]),
            Route("/api/resume", api(self.resume), methods=["POST"]),
            Route("/api/forget-session", api(self.forget_session), methods=["POST"]),
            Route("/api/prefs", api(self.prefs), methods=["POST"]),
            Route("/api/claude-desktop", api(self.claude_desktop), methods=["POST"]),
            Route("/api/remote/{action}", api(self.remote_action), methods=["GET", "POST"]),
        ]
        return Starlette(routes=routes)

    async def _static(self, request: Request):
        name = request.path_params["name"]
        f = (STATIC / name).resolve()
        if f.parent != STATIC.resolve() or not f.is_file():
            return Response(status_code=404)
        return FileResponse(f)

    def start(self) -> "Dashboard":
        cfg = config.load()
        self.port = _free_port(int(cfg.get("dashboard_port", 8766)))
        policy.PROTECTED_PORTS.add(self.port)
        uv_cfg = uvicorn.Config(self.app(), host="127.0.0.1", port=self.port, log_level="error", access_log=False,
                                log_config=None)
        self._server = uvicorn.Server(uv_cfg)
        threading.Thread(target=self._server.run, name="workhand-dashboard", daemon=True).start()
        for _ in range(50):
            if self._server.started:
                break
            time.sleep(0.05)
        broker.popup_opener = self.open_popup
        return self

    def url(self, path: str = "/") -> str:
        return f"http://127.0.0.1:{self.port}{path}?t={self.token}"

    def open_dashboard(self) -> None:
        webbrowser.open(self.url("/"))

    def open_popup(self, rid: str) -> None:
        """Show the approval window. pywebview window if available, else the default browser."""
        url = self.url(f"/approve/{rid}")
        env = dict(os.environ, WORKHAND_POPUP_URL=url)  # token passed via env, not on the command line
        from ..winapp import frozen, gui_command
        argv = gui_command("popup") if frozen() else [sys.executable, "-m", "workhand.ui.popup"]
        try:
            import webview  # noqa: F401  (only to check it is installed)

            subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except ImportError:
            webbrowser.open(url)
