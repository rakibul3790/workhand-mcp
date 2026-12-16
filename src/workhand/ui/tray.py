"""System-tray icon (always visible while Workhand runs) + kill-switch hotkey."""

from __future__ import annotations

import threading

from .. import audit
from ..approval import broker

HOTKEY = "<ctrl>+<alt>+<shift>+p"


def make_icon(paused: bool = False, remote_on: bool = False):
    from PIL import Image, ImageDraw

    s = 64
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    top, bottom = ((239, 68, 68), (153, 27, 27)) if paused else ((45, 212, 191), (124, 58, 237))
    for y in range(s):
        t = y / (s - 1)
        c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
        d.line([(0, y), (s, y)], fill=c)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=16, fill=255)
    img.putalpha(mask)
    # a simple open-hand glyph: palm + four fingers + thumb
    w = (255, 255, 255, 255)
    d.rounded_rectangle([20, 30, 44, 52], radius=7, fill=w)
    for i, x in enumerate((20, 26, 32, 38)):
        h = (14, 10, 11, 15)[i]
        d.rounded_rectangle([x, h, x + 5, 34], radius=3, fill=w)
    d.rounded_rectangle([42, 30, 50, 37], radius=3, fill=w)
    if remote_on:
        d.ellipse([46, 4, 60, 18], fill=(250, 204, 21, 255), outline=(0, 0, 0, 120))
    return img


def start_hotkey() -> None:
    """Ctrl+Alt+Shift+P = PAUSE everything (resume from tray/dashboard)."""
    try:
        from pynput import keyboard
    except ImportError:
        return

    def on_pause():
        if not broker.is_paused():
            broker.set_paused(True)
            broker.deny_all()
            audit.log("kill_switch", by="hotkey")

    def run():
        try:
            with keyboard.GlobalHotKeys({HOTKEY: on_pause}) as h:
                h.join()
        except Exception as e:
            audit.log("hotkey_error", error=str(e))

    threading.Thread(target=run, name="workhand-hotkey", daemon=True).start()


def run_tray(dashboard, remote=None, on_quit=None) -> None:
    """Blocks (call from the main thread in app mode)."""
    import pystray

    def remote_on():
        return bool(remote and remote.status().get("running"))

    def refresh(icon):
        icon.icon = make_icon(broker.is_paused(), remote_on())
        icon.title = "Workhand · " + ("PAUSED" if broker.is_paused() else "Active") + (" · Remote ON" if remote_on() else "")

    def toggle_pause(icon, _item):
        broker.set_paused(not broker.is_paused())
        if broker.is_paused():
            broker.deny_all()
        refresh(icon)

    def toggle_remote(icon, _item):
        if not remote:
            return
        remote.stop() if remote_on() else remote.start()
        refresh(icon)

    def toggle_visible(icon, _item):
        from .. import config
        cfg = config.load()
        config.update(visible_mode=not cfg.get("visible_mode", True))
        audit.log("settings_changed", by="user (tray)", keys=["visible_mode"])

    def copy_address(icon, _item):
        if not remote:
            return
        info = remote.connection_info()
        if info.get("url"):
            import pyperclip
            pyperclip.copy(info["url"])
            icon.notify("Connector address copied. Paste it only into your AI's connector settings.", "Workhand")

    def visible_on(_item=None):
        from .. import config
        return bool(config.load().get("visible_mode", True))

    def quit_(icon, _item):
        if remote:
            remote.stop()
        icon.stop()
        if on_quit:
            on_quit()

    menu = pystray.Menu(
        pystray.MenuItem("Open dashboard", lambda i, _: dashboard.open_dashboard(), default=True),
        pystray.MenuItem(lambda _: "Resume Workhand" if broker.is_paused() else "Pause Workhand (kill switch)", toggle_pause),
        pystray.MenuItem(lambda _: "Turn remote OFF" if remote_on() else "Turn remote ON", toggle_remote, visible=remote is not None),
        pystray.MenuItem("Copy connector address", copy_address, visible=remote is not None),
        pystray.MenuItem("Visible mode (AI works on screen only)", toggle_visible, checked=visible_on),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit Workhand", quit_),
    )
    icon = pystray.Icon("workhand", make_icon(broker.is_paused(), remote_on()), "Workhand", menu)

    def ticker():
        import time

        while True:
            time.sleep(3)
            try:
                refresh(icon)
            except Exception:
                pass

    threading.Thread(target=ticker, daemon=True).start()
    icon.run()
