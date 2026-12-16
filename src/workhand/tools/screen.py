"""Screenshots (with protected windows blacked out), screen info and OCR."""

from __future__ import annotations

import io
from dataclasses import dataclass

from mcp.server.fastmcp import Context, Image

from .. import config, win
from ..approval import broker, clean
from ..policy import Risk, Verdict


@dataclass
class ShotMap:
    left: int = 0
    top: int = 0
    scale: float = 1.0  # screen pixels per screenshot pixel


LAST_MAP = ShotMap()


def to_screen(x: float, y: float, coords: str) -> tuple[int, int]:
    """Convert screenshot coordinates to real screen coordinates."""
    if coords == "screenshot":
        return int(LAST_MAP.left + x * LAST_MAP.scale), int(LAST_MAP.top + y * LAST_MAP.scale)
    return int(x), int(y)


def _grab(region: tuple[int, int, int, int] | None, monitor: int):
    """Returns (PIL image, left, top). region = (left, top, width, height) in screen pixels."""
    import mss
    from PIL import Image as PImage

    with mss.mss() as sct:
        if region:
            l, t, w, h = region
            mon = {"left": l, "top": t, "width": w, "height": h}
        else:
            mon = sct.monitors[monitor if 0 <= monitor < len(sct.monitors) else 0]
        raw = sct.grab(mon)
        img = PImage.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        return img, mon["left"], mon["top"]


def _blackout(img, left: int, top: int, cfg: dict) -> int:
    """Paint protected windows black. Returns how many were hidden."""
    from PIL import ImageDraw

    if not win.IS_WIN:
        return 0
    titles = cfg.get("screen_blackout_titles", [])
    d = ImageDraw.Draw(img)
    n = 0
    for w in win.list_windows():
        if w["title"] == "Workhand overlay":
            continue  # excluded from capture by Windows already; don't paint over the screen
        if w["minimized"] or not win.is_protected_title(w["title"], titles):
            continue
        l, t, r, b = w["rect"]
        d.rectangle([l - left, t - top, r - left, b - top], fill=(0, 0, 0))
        n += 1
    return n


def register(mcp) -> None:
    @mcp.tool()
    async def screen_info(ctx: Context = None) -> dict:
        """Monitor sizes/positions, mouse position and the active window title."""
        import mss

        await broker.check(ctx, "screen_info", "", Verdict(Risk.GREEN, ["read-only"]), "Read screen info")
        with mss.mss() as sct:
            mons = [{"index": i, **m} for i, m in enumerate(sct.monitors)]
        info = {"monitors": mons, "note": "monitor 0 = all screens combined"}
        if win.IS_WIN:
            import pyautogui

            info["mouse"] = list(pyautogui.position())
            title = win.foreground_title()
            cfg = config.load()
            info["active_window"] = "[hidden by Workhand]" if win.is_protected_title(title, cfg.get("screen_blackout_titles", [])) else title
        return clean(info)

    @mcp.tool()
    async def screenshot(monitor: int = 1, window_handle: int = 0, region: list[int] | None = None,
                         max_width: int = 1400, ctx: Context = None) -> list:
        """Take a screenshot. Choose a monitor (1 = main, 0 = all), a window_handle, or region [left, top, width, height].
        Password managers and Workhand's own windows are blacked out.
        Clicking/typing tools accept coordinates from THIS screenshot directly (coords="screenshot")."""
        cfg = config.load()
        await broker.check(ctx, "screenshot", "", Verdict(Risk.YELLOW, ["sees your screen"]),
                           "Take a screenshot of your screen", group="screen")
        reg = tuple(region) if region and len(region) == 4 else None
        if window_handle and win.IS_WIN:
            w = next((w for w in win.list_windows() if w["handle"] == window_handle), None)
            if not w:
                return ["No window with that handle. Call list_windows."]
            if win.is_protected_title(w["title"], cfg.get("screen_blackout_titles", [])):
                return ["That window is protected by Workhand and cannot be captured."]
            l, t, r, b = w["rect"]
            reg = (l, t, r - l, b - t)
        img, left, top = _grab(reg, monitor)
        hidden = _blackout(img, left, top, cfg)
        scale = 1.0
        if img.width > max_width:
            scale = img.width / max_width
            img = img.resize((max_width, int(img.height / scale)))
        LAST_MAP.left, LAST_MAP.top, LAST_MAP.scale = left, top, scale
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        note = (f"Screenshot {img.width}x{img.height}. Screen origin ({left},{top}), scale {scale:.3f}. "
                f"Pass coords='screenshot' to click/move tools to use these pixel positions."
                + (f" {hidden} protected window(s) blacked out." if hidden else ""))
        return [note, Image(data=buf.getvalue(), format="jpeg")]

    @mcp.tool()
    async def read_screen_text(monitor: int = 1, window_handle: int = 0, region: list[int] | None = None,
                               ctx: Context = None) -> dict:
        """OCR: read the text on screen (built-in Windows OCR) with each line's screen position (center x,y)."""
        cfg = config.load()
        win.require_windows()
        await broker.check(ctx, "read_screen_text", "", Verdict(Risk.YELLOW, ["reads text on your screen"]),
                           "Read text on your screen (OCR)", group="screen")
        reg = tuple(region) if region and len(region) == 4 else None
        if window_handle:
            w = next((w for w in win.list_windows() if w["handle"] == window_handle), None)
            if not w or win.is_protected_title(w["title"], cfg.get("screen_blackout_titles", [])):
                return {"error": "Window not found or protected."}
            l, t, r, b = w["rect"]
            reg = (l, t, r - l, b - t)
        img, left, top = _grab(reg, monitor)
        _blackout(img, left, top, cfg)
        try:
            from winsdk.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
            from winsdk.windows.media.ocr import OcrEngine
            from winsdk.windows.storage.streams import DataWriter
        except ImportError:
            return {"error": "Windows OCR needs the 'winsdk' package: pip install winsdk"}
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            return {"error": "No OCR language installed in Windows settings."}
        rgba = img.convert("RGBA")
        dw = DataWriter()
        dw.write_bytes(rgba.tobytes())
        sb = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.RGBA8,
                                                    rgba.width, rgba.height, BitmapAlphaMode.PREMULTIPLIED)
        res = await engine.recognize_async(sb)
        lines = []
        for line in res.lines:
            words = list(line.words)
            if not words:
                continue
            xs = [w.bounding_rect.x for w in words] + [w.bounding_rect.x + w.bounding_rect.width for w in words]
            ys = [w.bounding_rect.y for w in words] + [w.bounding_rect.y + w.bounding_rect.height for w in words]
            lines.append({"text": line.text, "x": int(left + (min(xs) + max(xs)) / 2), "y": int(top + (min(ys) + max(ys)) / 2)})
        return clean({"lines": lines, "coords": "screen"})
