"""Clipboard read/write (secrets in it are hidden from the AI)."""

from __future__ import annotations

from mcp.server.fastmcp import Context

from ..approval import broker, clean
from ..policy import Risk, Verdict


def register(mcp) -> None:
    @mcp.tool()
    async def read_clipboard(ctx: Context = None) -> str:
        """Read the text currently on the clipboard."""
        import pyperclip

        await broker.check(ctx, "read_clipboard", "", Verdict(Risk.YELLOW, ["reads your clipboard (could hold a password)"]),
                           "Read your clipboard", group="clipboard")
        return clean(pyperclip.paste() or "(clipboard is empty or not text)")

    @mcp.tool()
    async def write_clipboard(text: str, ctx: Context = None) -> str:
        """Put text on the clipboard."""
        import pyperclip

        await broker.check(ctx, "write_clipboard", "", Verdict(Risk.YELLOW, ["changes your clipboard"]),
                           "Copy text to your clipboard", text[:1500], group="clipboard")
        pyperclip.copy(text)
        return "Copied to clipboard"
