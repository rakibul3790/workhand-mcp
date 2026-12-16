"""Connects this PC to the Workhand Relay (outbound WebSocket) and passes MCP requests
from the relay to the local MCP HTTP server. Reconnects automatically."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time

from .. import __version__, audit, config


class RelayClient:
    def __init__(self, http_port: int) -> None:
        self.http_port = http_port
        self.connected = False
        self.public_base = ""
        self.error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws = None

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="workhand-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._loop and self._ws is not None:
            asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop)
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None
        self.connected = False

    # ------------------------------------------------------------------ loop
    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()

    async def _main(self) -> None:
        import httpx
        import websockets

        delay = 2
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.http_port}", timeout=400) as http:
            while not self._stop.is_set():
                url = config.load()["remote"].get("relay_url", "wss://relay.pebion.com/agent")
                sec = config.load_secrets()
                try:
                    async with websockets.connect(url, ping_interval=20, ping_timeout=30, max_size=8 * 1024 * 1024,
                                                  open_timeout=15) as ws:
                        self._ws = ws
                        await ws.send(json.dumps({"type": "hello", "device_id": sec["device_id"],
                                                  "secret": sec["device_secret"], "version": __version__}))
                        welcome = json.loads(await asyncio.wait_for(ws.recv(), 15))
                        if welcome.get("type") != "welcome":
                            self.error = welcome.get("error", "relay refused the connection")
                            audit.log("relay_error", error=self.error)
                            await asyncio.sleep(30)
                            continue
                        self.public_base = welcome["public_base"]
                        self.connected, self.error, delay = True, "", 2
                        audit.log("relay_connected", url=self.public_base)
                        async for raw in ws:
                            msg = json.loads(raw)
                            if msg.get("type") == "req":
                                asyncio.create_task(self._handle(ws, http, msg))
                except Exception as e:  # network down, relay restarting, ...
                    if not self._stop.is_set():
                        self.error = f"{type(e).__name__}: {e}"[:200]
                finally:
                    self._ws = None
                    if self.connected:
                        audit.log("relay_disconnected")
                    self.connected = False
                if self._stop.is_set():
                    break
                await asyncio.sleep(delay)
                delay = min(delay * 2, 60)

    async def _handle(self, ws, http, msg: dict) -> None:
        try:
            r = await http.request(msg["method"], msg["path"] + (("?" + msg["query"]) if msg.get("query") else ""),
                                   headers=msg.get("headers") or {}, content=base64.b64decode(msg.get("body") or ""))
            res = {"type": "res", "id": msg["id"], "status": r.status_code,
                   "headers": {k: v for k, v in r.headers.items()}, "body": base64.b64encode(r.content).decode()}
        except Exception as e:
            body = json.dumps({"error": f"local Workhand error: {type(e).__name__}"}).encode()
            res = {"type": "res", "id": msg["id"], "status": 502, "headers": {"content-type": "application/json"},
                   "body": base64.b64encode(body).decode()}
        try:
            await ws.send(json.dumps(res))
        except Exception:
            pass

    def status(self) -> dict:
        return {"connected": self.connected, "public_base": self.public_base, "error": self.error,
                "checked": time.time()}
