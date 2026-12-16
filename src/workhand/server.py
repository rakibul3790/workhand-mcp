"""Builds the Workhand MCP server (shared by local stdio mode and the HTTP/remote mode)."""

from __future__ import annotations

import sys

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from . import __version__, config
from .approval import broker
from .policy import Risk, Verdict
from .tools import register_all

INSTRUCTIONS = """Workhand lets you control the user's Windows PC: files, shell (PowerShell/cmd), apps & windows,
screen (screenshots + OCR), mouse & keyboard, UI controls by name, clipboard, system settings and the web.

How to work well:
- Prefer precise tools over pixels: files/shell tools for files, inspect_window + click_element for app buttons,
  and only fall back to screenshot + mouse_click when needed.
- After a screenshot, pass coords="screenshot" to mouse tools to click the pixel positions you saw.
- Many actions show the user an approval popup on their screen. Your call waits until they answer.
  If they deny or don't answer, DO NOT retry the same thing - ask the user what they want.
- Never try to change Workhand's settings, read its secrets, or click its windows; that is refused.
- Secrets in outputs are replaced with [REDACTED]. Don't try to recover them.
- If Workhand says it is PAUSED, stop and tell the user.
- VISIBLE MODE (on by default): the user wants to SEE you work. Use screenshot, mouse, keyboard,
  apps and UI controls. Background tools (run_command, file writes, installs, downloads) are refused
  while it is on; do the task through the screen instead (e.g. open the app and click), or ask the
  user to turn Visible mode off in the Workhand dashboard.
"""


def _dpi_aware() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor: real pixel coordinates everywhere
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def build(http: bool = False, port: int = 8765) -> FastMCP:
    _dpi_aware()
    kwargs = {}
    if http:
        # Requests reach us through a tunnel with a public Host header. Access is protected by
        # Workhand's access key (see remote/auth.py), so host-based DNS-rebinding checks are off.
        kwargs["transport_security"] = TransportSecuritySettings(enable_dns_rebinding_protection=False)
        # Plain JSON responses (no SSE stream) so requests can pass through the Workhand Relay.
        kwargs["json_response"] = True
    mcp = FastMCP("Workhand", instructions=INSTRUCTIONS, host="127.0.0.1", port=port, **kwargs)

    @mcp.tool()
    async def workhand_status(ctx: Context = None) -> dict:
        """Check Workhand: version, whether it is paused, and how approvals work. Call this first."""
        await broker.check(ctx, "workhand_status", "", Verdict(Risk.GREEN), "Check Workhand status")
        cfg = config.load()
        return {
            "version": __version__,
            "paused": broker.is_paused(),
            "visible_mode": bool(cfg.get("visible_mode", True)),
            "platform": sys.platform,
            "approval_timeout_sec": cfg.get("approval_timeout_sec"),
            "risk_levels": {
                "GREEN": "runs immediately (read-only)",
                "YELLOW": "asks once; user may allow for the whole session",
                "RED": "asks; user may save an always-allow rule",
                "CRITICAL": "asks every time with hold-to-confirm",
            },
        }

    register_all(mcp)
    return mcp
