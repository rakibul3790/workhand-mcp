"""Windows UI Automation: see an app's buttons/fields by name and press them reliably
(more robust than clicking pixel coordinates)."""

from __future__ import annotations

import asyncio

from mcp.server.fastmcp import Context

from .. import config, win
from ..approval import broker, clean
from ..policy import Risk, Verdict
from ..redact import redact


def _window(handle: int, title: str):
    win.require_windows()
    from pywinauto import Desktop

    cfg = config.load()
    d = Desktop(backend="uia")
    w = d.window(handle=handle) if handle else d.window(title_re=f"(?i).*{_re_escape(title)}.*")
    wt = w.window_text()
    if win.is_protected_title(wt, cfg.get("screen_blackout_titles", [])):
        raise PermissionError("That window is protected by Workhand.")
    return w


def _re_escape(s: str) -> str:
    import re

    return re.escape(s)


def _find(w, name: str, control_type: str, index: int):
    kw = {"title_re": f"(?i).*{_re_escape(name)}.*"} if name else {}
    if control_type:
        kw["control_type"] = control_type
    found = w.descendants(**kw)
    if not found:
        raise ValueError(f"No element matching name={name!r} type={control_type!r}. Use inspect_window.")
    if index >= len(found):
        raise ValueError(f"Only {len(found)} matches.")
    return found[index], len(found)


def register(mcp) -> None:
    @mcp.tool()
    async def inspect_window(handle: int = 0, title: str = "", control_type: str = "", limit: int = 150,
                             ctx: Context = None) -> dict:
        """List the buttons, fields, menus, etc. inside a window (name, type, screen center).
        Optionally filter by control_type: Button, Edit, MenuItem, Hyperlink, CheckBox, ComboBox, ListItem, TabItem, Text."""
        await broker.check(ctx, "inspect_window", title or str(handle), Verdict(Risk.GREEN, ["read-only"]),
                           "Inspect window controls")

        def _run():
            w = _window(handle, title)
            kw = {"control_type": control_type} if control_type else {}
            items = []
            for el in w.descendants(**kw):
                try:
                    info = el.element_info
                    r = el.rectangle()
                    if r.width() <= 0 or r.height() <= 0:
                        continue
                    name = info.name or ""
                    if not name and info.control_type in ("Pane", "Group", "Custom"):
                        continue
                    items.append({"name": name[:120], "type": info.control_type, "auto_id": info.automation_id,
                                  "x": r.mid_point().x, "y": r.mid_point().y, "enabled": el.is_enabled()})
                except Exception:
                    continue
                if len(items) >= limit:
                    break
            return {"window": w.window_text(), "count": len(items), "elements": items,
                    "note": "x,y are screen coordinates (use coords='screen' with mouse tools)"}
        return clean(await asyncio.to_thread(_run))

    @mcp.tool()
    async def click_element(name: str, handle: int = 0, title: str = "", control_type: str = "", index: int = 0,
                            ctx: Context = None) -> str:
        """Press a button/menu item/link/tab in a window by its visible name (from inspect_window)."""
        if broker.has_pending():
            return "An approval is waiting for the user; controls are frozen."
        w = _window(handle, title)
        el, n = _find(w, name, control_type, index)
        await broker.check(ctx, "click_element", f"{w.window_text()}::{name}", Verdict(Risk.YELLOW, ["presses a control"]),
                           f"Press '{el.element_info.name}' ({el.element_info.control_type}) in '{w.window_text()}'", group="ui")

        def _do():
            try:
                el.invoke()
            except Exception:
                el.click_input()
        await asyncio.to_thread(_do)
        return f"Pressed '{el.element_info.name}'" + (f" (match 1 of {n})" if n > 1 else "")

    @mcp.tool()
    async def set_field_text(name: str, text: str, handle: int = 0, title: str = "", index: int = 0,
                             ctx: Context = None) -> str:
        """Put text into a text box found by its name/label (replaces what was there)."""
        if broker.has_pending():
            return "An approval is waiting for the user; controls are frozen."
        w = _window(handle, title)
        el, _ = _find(w, name, "Edit", index)
        v = Verdict(Risk.YELLOW, ["fills a field"])
        if redact(text) != text or "password" in (el.element_info.name or "").lower():
            v.locked = True
            v.raise_to(Risk.RED, "looks like a password / secret field")
        await broker.check(ctx, "set_field_text", f"{w.window_text()}::{name}", v,
                           f"Fill '{el.element_info.name}' in '{w.window_text()}'", redact(text)[:1500], group="ui")

        def _do():
            try:
                el.set_edit_text(text)
            except Exception:
                el.click_input()
                el.type_keys("^a{BACKSPACE}", set_foreground=True)
                el.type_keys(text, with_spaces=True, with_newlines=True, set_foreground=True)
        await asyncio.to_thread(_do)
        return "Field filled"
