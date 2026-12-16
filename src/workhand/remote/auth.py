"""Access-key gate in front of the MCP HTTP endpoint.

Accepted forms:
  POST /mcp            + header  Authorization: Bearer <key>
  POST /k/<key>/mcp    (key in the path, for connectors that only take a URL)

Wrong keys are rate-limited per client IP; nothing about Workhand is revealed to strangers.
"""

from __future__ import annotations

import json
import secrets
import time
from collections import defaultdict, deque

from .. import audit, config

MAX_FAILS = 10
WINDOW = 600
BAN = 900


class KeyAuth:
    def __init__(self, app, key_getter=None) -> None:
        self.app = app
        self.key_getter = key_getter or (lambda: config.load_secrets()["access_key"])
        self.fails: dict[str, deque] = defaultdict(deque)
        self.banned: dict[str, float] = {}

    @staticmethod
    def _ip(scope) -> str:
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        return headers.get("cf-connecting-ip") or headers.get("x-forwarded-for", "").split(",")[0].strip() or \
            (scope.get("client") or ("?",))[0]

    async def _reject(self, send, status: int) -> None:
        body = json.dumps({"error": "unauthorized" if status == 401 else "too many attempts"}).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)  # lifespan etc.

        ip = self._ip(scope)
        now = time.time()
        if self.banned.get(ip, 0) > now:
            return await self._reject(send, 429)

        key = self.key_getter()
        path: str = scope.get("path", "")
        ok = False
        if path.startswith("/k/"):
            parts = path.split("/", 3)  # ['', 'k', '<key>', 'mcp...']
            if len(parts) >= 3 and secrets.compare_digest(parts[2], key):
                ok = True
                rest = "/" + parts[3] if len(parts) > 3 else "/mcp"
                scope = dict(scope, path=rest, raw_path=rest.encode())
        else:
            headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            auth = headers.get("authorization", "")
            if auth.lower().startswith("bearer ") and secrets.compare_digest(auth[7:].strip(), key):
                ok = True

        if not ok:
            q = self.fails[ip]
            q.append(now)
            while q and now - q[0] > WINDOW:
                q.popleft()
            if len(q) >= MAX_FAILS:
                self.banned[ip] = now + BAN
                audit.log("remote_ban", ip=ip, why="too many wrong access keys")
            return await self._reject(send, 401)

        self.fails.pop(ip, None)
        return await self.app(scope, receive, send)
