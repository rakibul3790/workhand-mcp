"""End-to-end: real MCP client -> HTTP (with access key) -> Workhand -> approval -> dashboard API decides."""

import asyncio
import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("WORKHAND_HOME", "/tmp/workhand-test-home")

import uvicorn  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamablehttp_client  # noqa: E402

from workhand import backup, config  # noqa: E402
from workhand.approval import broker  # noqa: E402
from workhand.remote.auth import KeyAuth  # noqa: E402
from workhand.server import build  # noqa: E402
from workhand.ui.dashboard import Dashboard  # noqa: E402


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def stack():
    work = Path(tempfile.mkdtemp(dir=Path.home()))
    config.update(allowed_roots=[str(Path.home())], approval_timeout_sec=20, rules=[], visible_mode=False)
    broker.set_paused(False)
    dash = Dashboard("app")
    dash.start()
    port = _port()
    mcp = build(http=True, port=port)
    srv = uvicorn.Server(uvicorn.Config(KeyAuth(mcp.streamable_http_app()), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    broker.popup_opener = None  # no GUI in tests; the test plays the user via the dashboard API
    yield {"port": port, "dash": dash, "work": work, "key": config.load_secrets()["access_key"]}


def _approver(dash, decision, stop):
    """Acts like the user clicking in the popup."""
    with httpx.Client(base_url=f"http://127.0.0.1:{dash.port}", headers={"x-workhand-ui": dash.token}) as c:
        while not stop.is_set():
            for r in c.get("/api/state").json()["pending"]:
                c.post("/api/decide", json={"id": r["id"], "decision": decision})
            time.sleep(0.1)


async def _call(port, key, tool, args, via_path=True):
    url = f"http://127.0.0.1:{port}/k/{key}/mcp" if via_path else f"http://127.0.0.1:{port}/mcp"
    headers = None if via_path else {"Authorization": f"Bearer {key}"}
    async with streamablehttp_client(url, headers=headers) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await s.call_tool(tool, args)


def run(coro):
    return asyncio.run(coro)


def test_auth_rejects_bad_key(stack):
    r = httpx.post(f"http://127.0.0.1:{stack['port']}/mcp", json={})
    assert r.status_code == 401
    r = httpx.post(f"http://127.0.0.1:{stack['port']}/k/wrong/mcp", json={})
    assert r.status_code == 401


def test_dashboard_requires_token(stack):
    r = httpx.get(f"http://127.0.0.1:{stack['dash'].port}/api/state")
    assert r.status_code == 403
    r = httpx.get(f"http://127.0.0.1:{stack['dash'].port}/api/state", headers={"x-workhand-ui": stack["dash"].token})
    assert r.status_code == 200 and "paused" in r.json()


def test_green_runs_without_asking(stack):
    res = run(_call(stack["port"], stack["key"], "list_dir", {"path": str(stack["work"])}, via_path=False))
    assert not res.isError


def test_write_needs_approval_then_works(stack):
    target = stack["work"] / "hello.txt"
    stop = threading.Event()
    t = threading.Thread(target=_approver, args=(stack["dash"], "once", stop), daemon=True)
    t.start()
    try:
        res = run(_call(stack["port"], stack["key"], "write_file", {"path": str(target), "content": "hi from AI"}))
    finally:
        stop.set()
    assert not res.isError, res.content
    assert target.read_text() == "hi from AI"
    assert any(h["path"] == str(target) for h in backup.history())


def test_deny_blocks(stack):
    target = stack["work"] / "denied.txt"
    stop = threading.Event()
    threading.Thread(target=_approver, args=(stack["dash"], "deny", stop), daemon=True).start()
    try:
        res = run(_call(stack["port"], stack["key"], "write_file", {"path": str(target), "content": "x"}))
    finally:
        stop.set()
    assert res.isError and "DENIED" in res.content[0].text
    assert not target.exists()


def test_self_protection(stack):
    res = run(_call(stack["port"], stack["key"], "write_file",
                    {"path": str(config.paths.config_file()), "content": "{}"}))
    assert res.isError and "self-protection" in res.content[0].text


def test_secrets_redacted_after_locked_approval(stack):
    env = stack["work"] / ".env"
    env.write_text("API_KEY=" + "sk-" + "ant-api03-SUPERSECRETVALUE1234567890\nNAME=demo\n")
    stop = threading.Event()
    threading.Thread(target=_approver, args=(stack["dash"], "once", stop), daemon=True).start()
    try:
        res = run(_call(stack["port"], stack["key"], "read_file", {"path": str(env)}))
    finally:
        stop.set()
    text = res.content[0].text
    assert "SUPERSECRET" not in text and "NAME=demo" in text


def test_pause_refuses_everything(stack):
    broker.set_paused(True)
    try:
        res = run(_call(stack["port"], stack["key"], "list_dir", {"path": str(stack["work"])}))
        assert res.isError and "PAUSED" in res.content[0].text
    finally:
        broker.set_paused(False)


def test_undo_restores(stack):
    target = stack["work"] / "hello.txt"
    rec = next(h for h in backup.history() if h["path"] == str(target) and not h["undone"])
    assert backup.undo(rec["id"]) in ("Undone",)
