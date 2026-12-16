"""Approval broker + guard.

Every tool calls `await guard.check(...)` before doing anything. The guard decides
from the risk Verdict whether to run automatically, refuse, or ask the user. Asking
happens on the user's own screen (popup / dashboard); the AI cannot answer for them.
"""

from __future__ import annotations

import asyncio
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field, fields
from typing import Any

from . import audit, config, paths
from .policy import Risk, Verdict, fingerprint
from .redact import redact, redact_obj


class Denied(PermissionError):
    pass


# Tools that work in the background, out of the user's sight. Refused while Visible mode is on.
BACKGROUND_TOOLS = {
    "run_command", "stop_background", "write_file", "edit_file", "make_folder", "move_path", "copy_path",
    "delete_path", "install_app", "download_file",
}


@dataclass
class ApprovalRequest:
    id: str
    tool: str
    group: str
    client: str
    transport: str
    summary: str
    detail: str
    risk: str
    reasons: list[str]
    locked: bool
    options: list[str]
    hold_to_confirm: bool
    created: float
    timeout: int
    decision: str | None = None
    _event: threading.Event = field(default_factory=threading.Event, repr=False)

    def public(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self) if not f.name.startswith("_")}
        d["reasons"] = list(self.reasons)
        d["options"] = list(self.options)
        d["expires_in"] = max(0, int(self.created + self.timeout - time.time()))
        return d


class Broker:
    def __init__(self) -> None:
        self.pending: dict[str, ApprovalRequest] = {}
        self.session_allow: set[tuple[str, str]] = set()
        self.clients: dict[str, dict] = {}
        self._recent: deque[float] = deque()
        self._lock = threading.Lock()
        self.transport = "local"
        self.popup_opener = None  # set by the UI layer: callable(request_id) -> None
        self.last_activity = 0.0  # when an AI action last ran (drives the on-screen overlay)
        self.last_client = ""

    # ------------------------------------------------------------ state
    @staticmethod
    def is_paused() -> bool:
        return paths.pause_flag().exists()

    @staticmethod
    def set_paused(paused: bool) -> None:
        f = paths.pause_flag()
        if paused:
            f.write_text(str(time.time()), encoding="utf-8")
        elif f.exists():
            f.unlink()
        audit.log("paused" if paused else "resumed", by="user")

    def has_pending(self) -> bool:
        with self._lock:
            return any(r.decision is None for r in self.pending.values())

    def list_pending(self) -> list[dict]:
        with self._lock:
            return [r.public() for r in self.pending.values() if r.decision is None]

    def get(self, rid: str) -> ApprovalRequest | None:
        with self._lock:
            return self.pending.get(rid)

    # ------------------------------------------------------------ decide
    def decide(self, rid: str, decision: str) -> bool:
        with self._lock:
            req = self.pending.get(rid)
            if not req or req.decision is not None:
                return False
            if decision not in req.options:
                decision = "deny"
            req.decision = decision
        req._event.set()
        return True

    def deny_all(self) -> None:
        with self._lock:
            ids = [r.id for r in self.pending.values() if r.decision is None]
        for rid in ids:
            self.decide(rid, "deny")

    # ------------------------------------------------------------ helpers
    def _rate_limited(self, limit: int) -> bool:
        now = time.time()
        with self._lock:
            while self._recent and now - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= limit:
                return True
            self._recent.append(now)
        return False

    @staticmethod
    def _client_name(ctx: Any) -> str:
        try:
            info = ctx.session.client_params.clientInfo
            return f"{info.name} {info.version or ''}".strip()
        except Exception:
            return "Unknown AI"

    @staticmethod
    def _options(v: Verdict) -> tuple[list[str], bool]:
        if v.risk >= Risk.CRITICAL:
            return ["once", "deny"], True
        if v.locked:
            return ["once", "session", "deny"], True
        return ["once", "session", "always", "deny"], False

    def _touch(self, client: str) -> None:
        self.last_activity = time.time()
        self.last_client = client

    # ------------------------------------------------------------ main entry
    async def check(self, ctx: Any, tool: str, target: str, verdict: Verdict,
                    summary: str, detail: str = "", group: str | None = None) -> None:
        """group: tools sharing one "allow for this session" answer (e.g. all mouse/keyboard tools)."""
        cfg = config.load()
        client = self._client_name(ctx)
        self.clients[client] = {"name": client, "transport": self.transport, "last_seen": time.time()}
        fp = fingerprint(tool, target)
        base = {"tool": tool, "client": client, "transport": self.transport,
                "summary": redact(summary), "risk": verdict.risk.name, "reasons": verdict.reasons}

        if self.is_paused():
            audit.log("refused", why="Workhand is paused (kill switch)", **base)
            raise Denied("Workhand is PAUSED by the user. Ask the user to resume it from the tray icon or dashboard.")

        if self._rate_limited(int(cfg.get("max_actions_per_minute", 90))):
            audit.log("refused", why="rate limit", **base)
            raise Denied("Too many actions in one minute. Slow down and try again shortly.")

        if cfg.get("visible_mode", True) and tool in BACKGROUND_TOOLS:
            audit.log("refused", why="visible mode", **base)
            raise Denied("Visible mode is ON: the user wants to watch you work, so background tools like this are off. "
                         "Do it through the screen instead (open the app, click, type), or ask the user to turn "
                         "Visible mode off in the Workhand dashboard.")

        if verdict.hard_deny:
            audit.log("refused", why="self-protection", **base)
            raise Denied("Refused: " + "; ".join(verdict.reasons) +
                         ". Only the user can change Workhand's settings, from the Workhand dashboard.")

        if verdict.risk == Risk.GREEN and not verdict.locked:
            audit.log("auto", **base)
            self._touch(client)
            return

        if verdict.risk < Risk.CRITICAL and not verdict.locked:
            if any(r["tool"] == tool and r["fingerprint"] == fp for r in cfg.get("rules", [])):
                audit.log("allowed", by="always-rule", **base)
                self._touch(client)
                return
            if (group or tool, "*") in self.session_allow:
                audit.log("allowed", by="session", **base)
                self._touch(client)
                return
        if verdict.locked and verdict.risk < Risk.CRITICAL and (tool, fp) in self.session_allow:
            audit.log("allowed", by="session", **base)
            self._touch(client)
            return

        options, hold = self._options(verdict)
        timeout = int(cfg.get("approval_timeout_sec", 120))
        req = ApprovalRequest(
            id=uuid.uuid4().hex[:16], tool=tool, group=group or tool, client=client, transport=self.transport,
            summary=redact(summary, config.all_secret_values()),
            detail=redact(detail, config.all_secret_values())[:6000],
            risk=verdict.risk.name, reasons=list(verdict.reasons), locked=verdict.locked,
            options=options, hold_to_confirm=hold, created=time.time(), timeout=timeout,
        )
        with self._lock:
            self.pending[req.id] = req
        audit.log("asked", request_id=req.id, **base)

        if self.popup_opener:
            try:
                self.popup_opener(req.id)
            except Exception as e:  # popup failure must never auto-approve
                audit.log("popup_error", error=str(e))

        got = await asyncio.to_thread(req._event.wait, timeout)
        decision = req.decision if got else "timeout"
        with self._lock:
            self.pending.pop(req.id, None)

        if decision in ("once", "session", "always"):
            if decision == "session":
                self.session_allow.add((tool, fp) if verdict.locked else (group or tool, "*"))
            elif decision == "always":
                config.add_rule(tool, fp)
            audit.log("allowed", by=f"user:{decision}", request_id=req.id, **base)
            self._touch(client)
            return

        audit.log("denied", by="user" if decision == "deny" else "timeout", request_id=req.id, **base)
        if decision == "timeout":
            raise Denied("No answer from the user in time, so this was NOT done. Ask the user before trying again.")
        raise Denied("The user DENIED this action. Do not retry it; ask the user what to do instead.")


broker = Broker()


def clean(result: Any) -> Any:
    """Redact secrets from anything a tool returns to the AI."""
    return redact_obj(result, config.all_secret_values())
