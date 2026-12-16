"""MCP client -> Workhand Relay -> (WebSocket) -> Workhand app -> tools. Also checks Visible mode."""

import asyncio
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("WORKHAND_HOME", "/tmp/workhand-test-home")
RELAY_DATA = tempfile.mkdtemp()
os.environ["RELAY_DATA"] = RELAY_DATA

import uvicorn  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamablehttp_client  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "relay"))
from workhand import config  # noqa: E402
from workhand.approval import broker  # noqa: E402
from workhand.remote.auth import KeyAuth  # noqa: E402
from workhand.remote.tunnel import RemoteManager  # noqa: E402
from workhand.server import build  # noqa: E402


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(app, port):
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)


@pytest.fixture(scope="module")
def stack():
    import relay_server

    rport, aport = _port(), _port()
    relay_server.PUBLIC_BASE = f"http://127.0.0.1:{rport}"
    _serve(relay_server.app, rport)
    broker.set_paused(False)
    broker.popup_opener = None
    config.update(remote={"provider": "relay", "relay_url": f"ws://127.0.0.1:{rport}/agent", "auto_off_minutes": 0},
                  visible_mode=True)
    _serve(KeyAuth(build(http=True, port=aport).streamable_http_app()), aport)
    rm = RemoteManager(aport)
    st = rm.start()
    assert st["running"]
    for _ in range(50):
        if rm.relay.connected:
            break
        time.sleep(0.1)
    assert rm.relay.connected, rm.relay.error
    yield {"rm": rm, "rport": rport, "url": rm.connection_info()["url"]}
    rm.stop()


async def _call(url, tool, args):
    async with streamablehttp_client(url) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await s.call_tool(tool, args)


def test_url_is_permanent_shape(stack):
    sec = config.load_secrets()
    assert f"/d/{sec['device_id']}/k/" in stack["url"] and stack["url"].endswith("/mcp")


def test_status_through_relay(stack):
    res = asyncio.run(_call(stack["url"], "workhand_status", {}))
    assert not res.isError and '"visible_mode": true' in res.content[0].text


def test_visible_mode_blocks_background_tools(stack):
    res = asyncio.run(_call(stack["url"], "run_command", {"command": "dir"}))
    assert res.isError and "Visible mode" in res.content[0].text


def test_wrong_key_through_relay(stack):
    bad = stack["url"].replace("/k/", "/k/x")
    r = httpx.post(bad, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 401


def test_offline_device(stack):
    r = httpx.post(f"http://127.0.0.1:{stack['rport']}/d/zzzzzzzzzzzzzzzzzzzz/k/x/mcp", json={})
    assert r.status_code == 503


def test_device_secret_is_enforced(stack):
    import json

    import websockets

    async def go():
        async with websockets.connect(f"ws://127.0.0.1:{stack['rport']}/agent") as ws:
            await ws.send(json.dumps({"type": "hello", "device_id": config.load_secrets()["device_id"], "secret": "y" * 40}))
            return json.loads(await ws.recv())
    assert asyncio.run(go())["type"] == "error"


def test_visible_mode_off_allows_with_approval(stack):
    config.update(visible_mode=False)
    try:
        res = asyncio.run(_call(stack["url"], "run_command", {"command": "echo hello-relay"}))
        assert not res.isError and "hello-relay" in res.content[0].text
    finally:
        config.update(visible_mode=True)
