"""Workhand Relay: gives every Workhand PC a permanent public MCP address with zero setup.

    AI (Claude.ai, Muse...) --HTTPS--> relay.example.com/d/<device_id>/k/<key>/mcp
                                         |
                    (WebSocket the PC opened itself, outbound only)
                                         |
                                     Workhand app on the PC --> local MCP server

The PC connects OUT to the relay, so no port forwarding, router or domain setup is needed.
The access key is checked on the PC, not here. The relay only knows device ids and a hash of
each device's secret (first connection registers the device).

Run:  uvicorn relay_server:app --host 127.0.0.1 --port 8792 --ws-ping-interval 20
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

DATA = Path(os.environ.get("RELAY_DATA", Path(__file__).parent / "data"))
DATA.mkdir(parents=True, exist_ok=True)
DEVICES_FILE = DATA / "devices.json"
PUBLIC_BASE = os.environ.get("RELAY_PUBLIC_BASE", "https://relay.pebion.com").rstrip("/")
MAX_BODY = 4 * 1024 * 1024
REQ_TIMEOUT = 330          # approvals can wait up to ~5 minutes
MAX_PENDING_PER_DEVICE = 24
IP_LIMIT_PER_MIN = 240
ID_RE = re.compile(r"^[a-z0-9]{16,40}$")
FORWARD_REQ_HEADERS = {"content-type", "accept", "mcp-session-id", "mcp-protocol-version", "authorization", "last-event-id"}
FORWARD_RES_HEADERS = {"content-type", "mcp-session-id", "mcp-protocol-version", "allow"}


class Device:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.pending: dict[str, asyncio.Future] = {}
        self.send_lock = asyncio.Lock()
        self.connected_at = time.time()


devices: dict[str, Device] = {}
_ip_hits: dict[str, deque] = defaultdict(deque)


def _load_registry() -> dict:
    try:
        return json.loads(DEVICES_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_registry(reg: dict) -> None:
    tmp = DEVICES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=1))
    tmp.replace(DEVICES_FILE)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _client_ip(request: Request) -> str:
    return request.headers.get("cf-connecting-ip") or request.headers.get("x-real-ip") or \
        (request.client.host if request.client else "?")


def _rate_ok(ip: str) -> bool:
    now = time.time()
    q = _ip_hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= IP_LIMIT_PER_MIN:
        return False
    q.append(now)
    return True


# ------------------------------------------------------------------ PC side

async def agent(ws: WebSocket) -> None:
    await ws.accept()
    try:
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), 15))
    except Exception:
        await ws.close(code=4000)
        return
    dev_id, secret = str(hello.get("device_id", "")), str(hello.get("secret", ""))
    if hello.get("type") != "hello" or not ID_RE.match(dev_id) or len(secret) < 32:
        await ws.send_text(json.dumps({"type": "error", "error": "bad hello"}))
        await ws.close(code=4001)
        return
    reg = _load_registry()
    rec = reg.get(dev_id)
    if rec is None:
        reg[dev_id] = {"hash": _hash(secret), "created": time.time(), "last_seen": time.time()}
        _save_registry(reg)
    elif not secrets.compare_digest(rec["hash"], _hash(secret)):
        await ws.send_text(json.dumps({"type": "error", "error": "device secret mismatch"}))
        await ws.close(code=4003)
        return
    else:
        rec["last_seen"] = time.time()
        _save_registry(reg)

    old = devices.get(dev_id)
    if old:
        try:
            await old.ws.close(code=4009)
        except Exception:
            pass
    dev = Device(ws)
    devices[dev_id] = dev
    await ws.send_text(json.dumps({"type": "welcome", "public_base": f"{PUBLIC_BASE}/d/{dev_id}"}))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            if msg.get("type") == "res":
                fut = dev.pending.pop(msg.get("id"), None)
                if fut and not fut.done():
                    fut.set_result(msg)
            elif msg.get("type") == "ping":
                async with dev.send_lock:
                    await ws.send_text('{"type":"pong"}')
    except (WebSocketDisconnect, RuntimeError, json.JSONDecodeError):
        pass
    finally:
        if devices.get(dev_id) is dev:
            devices.pop(dev_id, None)
        for fut in dev.pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("device disconnected"))


# ------------------------------------------------------------------ AI side

async def forward(request: Request) -> Response:
    ip = _client_ip(request)
    if not _rate_ok(ip):
        return JSONResponse({"error": "rate limited"}, 429)
    dev_id = request.path_params["device_id"]
    path = "/" + request.path_params.get("path", "")
    if request.method == "GET":
        # Streamable HTTP lets servers decline the optional GET event stream.
        return Response(status_code=405, headers={"Allow": "POST, DELETE"})
    dev = devices.get(dev_id)
    if not dev:
        return JSONResponse({"error": "This PC is offline. Make sure the Workhand app is running and Remote is on."}, 503)
    if len(dev.pending) >= MAX_PENDING_PER_DEVICE:
        return JSONResponse({"error": "too many requests in flight"}, 429)
    body = await request.body()
    if len(body) > MAX_BODY:
        return JSONResponse({"error": "request too large"}, 413)
    rid = uuid.uuid4().hex
    msg = {
        "type": "req", "id": rid, "method": request.method, "path": path, "query": request.url.query,
        "headers": {k: v for k, v in request.headers.items() if k.lower() in FORWARD_REQ_HEADERS},
        "body": base64.b64encode(body).decode(),
    }
    fut = asyncio.get_running_loop().create_future()
    dev.pending[rid] = fut
    try:
        async with dev.send_lock:
            await dev.ws.send_text(json.dumps(msg))
        res = await asyncio.wait_for(fut, REQ_TIMEOUT)
    except asyncio.TimeoutError:
        dev.pending.pop(rid, None)
        return JSONResponse({"error": "PC did not answer in time"}, 504)
    except Exception:
        dev.pending.pop(rid, None)
        return JSONResponse({"error": "PC disconnected"}, 502)
    headers = {k: v for k, v in (res.get("headers") or {}).items() if k.lower() in FORWARD_RES_HEADERS}
    return Response(base64.b64decode(res.get("body") or ""), status_code=int(res.get("status", 502)), headers=headers)


async def home(request: Request) -> Response:
    return HTMLResponse("<!doctype html><title>Workhand Relay</title><body style='font-family:system-ui;background:#0b0d12;"
                        "color:#e8ebf2;display:grid;place-items:center;height:100vh;margin:0'><div style='text-align:center'>"
                        "<h1>🖐️ Workhand Relay</h1><p>Permanent MCP addresses for "
                        "<a style='color:#2dd4bf' href='https://github.com/rakibul3790/workhand-mcp'>Workhand</a> PCs.</p></div>")


async def health(request: Request) -> Response:
    return JSONResponse({"ok": True, "online_devices": len(devices)})


app = Starlette(routes=[
    Route("/", home),
    Route("/health", health),
    Route("/d/{device_id}/{path:path}", forward, methods=["GET", "POST", "DELETE"]),
    WebSocketRoute("/agent", agent),
])
