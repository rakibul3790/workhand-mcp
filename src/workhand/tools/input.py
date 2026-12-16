"""Mouse and keyboard. Workhand's own windows and password managers can never be clicked or typed into,
and nothing can be clicked while an approval popup is waiting (so the AI can't approve itself)."""

from __future__ import annotations

import asyncio

from mcp.server.fastmcp import Context

from .. import config, win
from ..approval import broker
from ..policy import Risk, Verdict
from ..redact import redact
from . import screen


def _guard_target(x: int | None = None, y: int | None = None) -> None:
    if broker.has_pending():
        raise PermissionError("An approval is waiting for the user. Mouse/keyboard are frozen until they answer.")
    cfg = config.load()
    titles = cfg.get("screen_blackout_titles", [])
    title = win.title_at_point(x, y) if x is not None else win.foreground_title()
    if win.is_protected_title(title, titles):
        raise PermissionError("That window is protected by Workhand (its own windows / password managers).")


def _pg():
    win.require_windows()
    import pyautogui

    pyautogui.FAILSAFE = True  # slam the mouse into a screen corner to abort
    pyautogui.PAUSE = 0.05
    return pyautogui


def register(mcp) -> None:
    @mcp.tool()
    async def mouse_click(x: float, y: float, button: str = "left", clicks: int = 1,
                          coords: str = "screenshot", ctx: Context = None) -> str:
        """Click at a position. coords="screenshot" (default) uses pixel positions from the latest screenshot;
        coords="screen" uses real screen pixels (e.g. from read_screen_text or list_windows)."""
        pg = _pg()
        sx, sy = screen.to_screen(x, y, coords)
        _guard_target(sx, sy)
        await broker.check(ctx, "mouse_click", f"{sx},{sy}", Verdict(Risk.YELLOW, ["controls your mouse"]),
                           f"{button} click ×{clicks} at ({sx}, {sy}) on '{win.title_at_point(sx, sy)}'", group="ui")
        _guard_target(sx, sy)  # re-check after the wait
        pg.moveTo(sx, sy, duration=0.35, tween=pg.easeInOutQuad)  # glide so you can see where it goes
        pg.click(sx, sy, clicks=max(1, min(clicks, 3)), button=button, interval=0.08)
        return f"Clicked at ({sx}, {sy})"

    @mcp.tool()
    async def mouse_move(x: float, y: float, coords: str = "screenshot", ctx: Context = None) -> str:
        """Move the mouse (hover)."""
        pg = _pg()
        sx, sy = screen.to_screen(x, y, coords)
        _guard_target(sx, sy)
        await broker.check(ctx, "mouse_move", "", Verdict(Risk.YELLOW, ["controls your mouse"]), f"Move mouse to ({sx}, {sy})", group="ui")
        pg.moveTo(sx, sy, duration=0.35, tween=pg.easeInOutQuad)
        return f"Mouse at ({sx}, {sy})"

    @mcp.tool()
    async def mouse_drag(x1: float, y1: float, x2: float, y2: float, coords: str = "screenshot",
                         button: str = "left", ctx: Context = None) -> str:
        """Drag from one point to another (select, move, draw)."""
        pg = _pg()
        a, b = screen.to_screen(x1, y1, coords), screen.to_screen(x2, y2, coords)
        _guard_target(*a)
        _guard_target(*b)
        await broker.check(ctx, "mouse_drag", "", Verdict(Risk.YELLOW, ["controls your mouse"]), f"Drag {a} → {b}", group="ui")
        pg.moveTo(*a, duration=0.3)
        pg.dragTo(*b, duration=0.6, button=button)
        return f"Dragged {a} → {b}"

    @mcp.tool()
    async def scroll(amount: int, x: float | None = None, y: float | None = None, coords: str = "screenshot",
                     horizontal: bool = False, ctx: Context = None) -> str:
        """Scroll. Positive = up/right, negative = down/left. Optional position to scroll at."""
        pg = _pg()
        pos = screen.to_screen(x, y, coords) if x is not None and y is not None else None
        _guard_target(*(pos or (None, None)))
        await broker.check(ctx, "scroll", "", Verdict(Risk.YELLOW, ["controls your mouse"]), f"Scroll {amount}", group="ui")
        if pos:
            pg.moveTo(*pos)
        (pg.hscroll if horizontal else pg.scroll)(amount * 100)
        return "Scrolled"

    @mcp.tool()
    async def type_text(text: str, ctx: Context = None) -> str:
        """Type text into the focused window (any language, including Bengali/emoji, via the clipboard)."""
        pg = _pg()
        _guard_target()
        v = Verdict(Risk.YELLOW, ["types on your keyboard"])
        shown = redact(text)
        if shown != text:
            v.locked = True
            v.raise_to(Risk.RED, "text looks like a password / secret")
        await broker.check(ctx, "type_text", "", v, f"Type into '{win.foreground_title()}'",
                           shown[:2000], group="ui")
        _guard_target()
        if text.isascii() and "\n" not in text and len(text) < 300:
            pg.write(text, interval=0.01)
        else:
            import pyperclip

            old = None
            try:
                old = pyperclip.paste()
            except Exception:
                pass
            pyperclip.copy(text)
            pg.hotkey("ctrl", "v")
            await asyncio.sleep(0.3)
            if old is not None:
                pyperclip.copy(old)
        return f"Typed {len(text)} characters"

    @mcp.tool()
    async def press_keys(keys: str, ctx: Context = None) -> str:
        """Press a key or shortcut, e.g. "enter", "ctrl+s", "alt+tab", "win+d", "ctrl+shift+esc"."""
        pg = _pg()
        _guard_target()
        parts = [k.strip().lower() for k in keys.replace(" ", "").split("+") if k.strip()]
        alias = {"win": "winleft", "windows": "winleft", "control": "ctrl", "escape": "esc", "return": "enter"}
        parts = [alias.get(p, p) for p in parts]
        v = Verdict(Risk.YELLOW, ["presses keys"])
        if set(parts) & {"winleft"} and "r" in parts:
            v.raise_to(Risk.RED, "opens the Run dialog")
        await broker.check(ctx, "press_keys", keys, v, f"Press {keys} in '{win.foreground_title()}'", group="ui")
        _guard_target()
        pg.hotkey(*parts) if len(parts) > 1 else pg.press(parts[0])
        return f"Pressed {keys}"
