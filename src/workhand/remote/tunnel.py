"""Public address for browser-based AIs, always PERMANENT.

  relay      : Workhand Relay (default) - zero setup, the PC connects out to the relay

  cloudflare : named Cloudflare Tunnel (token) + your own hostname, e.g. workhand.yourdomain.com
  ngrok      : ngrok free static domain, e.g. something.ngrok-free.app
  quick      : temporary trycloudflare.com address (changes every start; for quick tests only)
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from .. import audit, config
from ..approval import broker
from ..redact import redact

CF_CANDIDATES = [
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
    r"C:\Program Files\cloudflared\cloudflared.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\cloudflared.exe"),
]


def _find(exe: str, extra: list[str] | None = None) -> str | None:
    found = shutil.which(exe)
    if found:
        return found
    for c in extra or []:
        if Path(c).is_file():
            return c
    return None


class RemoteManager:
    def __init__(self, http_port: int) -> None:
        self.http_port = http_port
        self.proc: subprocess.Popen | None = None
        self.public_url = ""
        self.error = ""
        self.started_at = 0.0
        self.auto_off_at = 0.0
        self.log: deque[str] = deque(maxlen=60)
        self._lock = threading.Lock()
        from .relay_client import RelayClient
        self.relay = RelayClient(http_port)

    # ---------------------------------------------------------------- status
    def running(self) -> bool:
        if self.relay.running():
            return True
        return self.proc is not None and self.proc.poll() is None

    def status(self) -> dict:
        cfg = config.load()["remote"]
        s = config.load_secrets()
        if self.relay.running():
            self.public_url = self.relay.public_base
            self.error = "" if self.relay.connected else (self.relay.error or "Connecting to the relay...")
        return {
            "available": True, "running": self.running(), "provider": cfg["provider"],
            "connected": self.relay.connected if self.relay.running() else self.running(),
            "public_url": self.public_url if self.running() else "", "error": self.error,
            "auto_off_at": self.auto_off_at if self.running() else 0, "http_port": self.http_port,
            "has_cloudflare_token": bool(s.get("cloudflare_tunnel_token")),
            "permanent": cfg["provider"] in ("relay", "cloudflare", "ngrok"),
            "log": [redact(x, config.all_secret_values()) for x in list(self.log)[-12:]],
        }

    # ---------------------------------------------------------------- control
    def start(self) -> dict:
        with self._lock:
            if self.running():
                return self.status()
            cfg = config.load()["remote"]
            sec = config.load_secrets()
            provider = cfg["provider"]
            host = (cfg.get("public_hostname") or "").strip()
            env = dict(os.environ)
            self.error, self.public_url = "", ""

            if provider == "relay":
                self.relay.start()
                self.started_at = time.time()
                mins = int(cfg.get("auto_off_minutes") or 0)
                self.auto_off_at = self.started_at + mins * 60 if mins > 0 else 0
                if self.auto_off_at:
                    threading.Thread(target=self._relay_timer, daemon=True).start()
                broker.transport = "remote/relay"
                audit.log("remote_on", by="user", provider="relay")
                for _ in range(30):
                    if self.relay.connected:
                        break
                    time.sleep(0.2)
                return self.status()

            if provider == "cloudflare":
                exe = _find("cloudflared", CF_CANDIDATES)
                if not exe:
                    return self._fail("cloudflared is not installed. Run: winget install Cloudflare.cloudflared")
                token = sec.get("cloudflare_tunnel_token")
                if not token:
                    return self._fail("Save your Cloudflare tunnel token first (Remote → Tunnel settings).")
                if not host:
                    return self._fail("Enter the public hostname you routed to this tunnel (e.g. workhand.yourdomain.com).")
                env["TUNNEL_TOKEN"] = token  # via env, so it never shows in the process list
                argv = [exe, "tunnel", "--no-autoupdate", "run"]
                self.public_url = f"https://{host}"
            elif provider == "ngrok":
                exe = _find("ngrok")
                if not exe:
                    return self._fail("ngrok is not installed. Run: winget install ngrok.ngrok  (then: ngrok config add-authtoken <token>)")
                if not host:
                    return self._fail("Enter your ngrok static domain (from dashboard.ngrok.com → Domains).")
                argv = [exe, "http", f"--url={host}", str(self.http_port), "--log=stdout"]
                self.public_url = f"https://{host}"
            elif provider == "quick":
                exe = _find("cloudflared", CF_CANDIDATES)
                if not exe:
                    return self._fail("cloudflared is not installed. Run: winget install Cloudflare.cloudflared")
                argv = [exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{self.http_port}"]
            else:
                return self._fail(f"Unknown tunnel type: {provider}")

            self.proc = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.started_at = time.time()
            mins = int(cfg.get("auto_off_minutes") or 0)
            self.auto_off_at = self.started_at + mins * 60 if mins > 0 else 0
            threading.Thread(target=self._reader, args=(self.proc, provider), daemon=True).start()
            threading.Thread(target=self._watchdog, args=(self.proc,), daemon=True).start()
            broker.transport = "remote/http"
            audit.log("remote_on", by="user", provider=provider, host=host or "(temporary)")
            time.sleep(1.0)
            if not self.running():
                return self._fail("The tunnel stopped right away. " + " | ".join(list(self.log)[-3:]))
            return self.status()

    def _relay_timer(self) -> None:
        while self.relay.running():
            if self.auto_off_at and time.time() >= self.auto_off_at:
                audit.log("remote_auto_off", by="timer")
                self.stop()
                return
            time.sleep(5)

    def stop(self) -> dict:
        with self._lock:
            if self.relay.running():
                self.relay.stop()
                audit.log("remote_off", by="user", provider="relay")
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                audit.log("remote_off", by="user")
            self.proc = None
            self.auto_off_at = 0
            broker.transport = "local-http"
            return self.status()

    def _fail(self, msg: str) -> dict:
        self.error = msg
        audit.log("remote_error", error=msg)
        return dict(self.status(), error=msg)

    def _reader(self, proc: subprocess.Popen, provider: str) -> None:
        assert proc.stdout
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            self.log.append(line[:400])
            if provider == "quick" and not self.public_url:
                m = re.search(r"https://[a-z0-9\-]+\.trycloudflare\.com", line)
                if m:
                    self.public_url = m.group(0)
            low = line.lower()
            if any(w in low for w in ("error", "failed", "unauthorized", "invalid")) and "retrying" not in low:
                self.error = redact(line[:300], config.all_secret_values())

    def _watchdog(self, proc: subprocess.Popen) -> None:
        while proc.poll() is None:
            if self.auto_off_at and time.time() >= self.auto_off_at:
                audit.log("remote_auto_off", by="timer")
                self.stop()
                return
            time.sleep(5)

    # ---------------------------------------------------------------- keys
    def rotate_key(self) -> dict:
        config.rotate_access_key()
        audit.log("access_key_rotated", by="user")
        return {"message": "New access key made. Old addresses stop working now; give your AI the new connector address."}

    def set_cloudflare_token(self, token: str) -> dict:
        token = token.strip()
        if len(token) < 30:
            return {"error": "That doesn't look like a Cloudflare tunnel token."}
        s = config.load_secrets()
        s["cloudflare_tunnel_token"] = token
        config.save_secrets(s)
        audit.log("cloudflare_token_saved", by="user")
        return {"message": "Token saved on this PC."}

    def connection_info(self) -> dict:
        key = config.load_secrets()["access_key"]
        local = f"http://127.0.0.1:{self.http_port}"
        cfg = config.load()["remote"]
        if cfg["provider"] == "relay":
            relay_http = cfg.get("relay_url", "wss://relay.pebion.com/agent").replace("wss://", "https://").replace("ws://", "http://")
            relay_http = relay_http.rsplit("/agent", 1)[0]
            base = self.relay.public_base or f"{relay_http}/d/{config.load_secrets()['device_id']}"
            note = ("Permanent address — it never changes. " +
                    ("Connected ✅" if self.relay.connected else "Remote is off or connecting; the address still stays the same."))
        elif self.running() and self.public_url:
            base = self.public_url
            note = "Permanent address — it stays the same every time." if self.status()["permanent"] else \
                "Temporary quick-tunnel address — it changes on every start. Use Cloudflare or ngrok for a permanent one."
        else:
            base = config.load()["remote"].get("public_hostname")
            base = f"https://{base}" if base else ""
            note = "Remote is off. This address works once you turn it on." if base else \
                "Set up a tunnel to get a public address. Local apps can use the local address."
        return {
            "url": f"{base}/k/{key}/mcp" if base else "",
            "base_url": f"{base}/mcp" if base else f"{local}/mcp",
            "local_url": f"{local}/mcp", "key": key, "note": note,
        }
