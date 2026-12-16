"""On-screen indicator while an AI is controlling the PC:
a glowing border around the screen + a small banner with a Stop button.

- Click-through border (never blocks your clicks), banner never steals keyboard focus.
- Hidden from screenshots (Windows 10 2004+), so the AI's view of the screen stays clean.
- Stop = kill switch (pauses Workhand and denies anything waiting).
"""

from __future__ import annotations

import sys
import threading
import time

from .. import config
from ..approval import broker

OVERLAY_TITLE = "Workhand overlay"
SHOW_SECONDS = 6
BORDER = 5


def _win_styles(hwnd: int, click_through: bool) -> None:
    import ctypes

    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80000, 0x20, 0x80, 0x08000000, 0x8
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
    if click_through:
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    try:
        user32.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
    except Exception:
        pass


class Overlay:
    def __init__(self) -> None:
        self.root = None
        self.visible = False
        self.edges = []
        self.banner = None
        self.label = None
        self.phase = 0

    def _hwnd(self, w) -> int:
        import ctypes

        return ctypes.windll.user32.GetParent(w.winfo_id()) or w.winfo_id()

    def build(self) -> None:
        import tkinter as tk

        self.root = tk.Tk()
        self.root.withdraw()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        geoms = [(sw, BORDER, 0, 0), (sw, BORDER, 0, sh - BORDER), (BORDER, sh, 0, 0), (BORDER, sh, sw - BORDER, 0)]
        for w, h, x, y in geoms:
            e = tk.Toplevel(self.root)
            e.title(OVERLAY_TITLE)
            e.overrideredirect(True)
            e.attributes("-topmost", True)
            e.configure(bg="#2dd4bf")
            e.geometry(f"{w}x{h}+{x}+{y}")
            e.withdraw()
            self.edges.append(e)

        b = tk.Toplevel(self.root)
        b.title(OVERLAY_TITLE)
        b.overrideredirect(True)
        b.attributes("-topmost", True)
        b.attributes("-alpha", 0.96)
        b.configure(bg="#11141b", highlightthickness=1, highlightbackground="#6366f1")
        frame = tk.Frame(b, bg="#11141b", padx=14, pady=7)
        frame.pack()
        self.label = tk.Label(frame, text="", fg="#e8ebf2", bg="#11141b", font=("Segoe UI", 10, "bold"))
        self.label.pack(side="left", padx=(0, 12))
        stop = tk.Button(frame, text="■ Stop", command=self.stop, fg="white", bg="#dc2626", activebackground="#b91c1c",
                         activeforeground="white", relief="flat", font=("Segoe UI", 9, "bold"), padx=10, pady=2, cursor="hand2")
        stop.pack(side="left")
        b.update_idletasks()
        bw = max(380, b.winfo_reqwidth())
        b.geometry(f"{bw}x{b.winfo_reqheight()}+{(sw - bw) // 2}+10")
        b.withdraw()
        self.banner = b

        self.root.update_idletasks()
        for e in self.edges:
            _win_styles(self._hwnd(e), click_through=True)
        _win_styles(self._hwnd(b), click_through=False)

    def stop(self) -> None:
        broker.set_paused(True)
        broker.deny_all()
        self.label.config(text="⏸  Workhand paused — resume from the tray or dashboard")

    def tick(self) -> None:
        try:
            cfg = config.load()
            pending = broker.has_pending()
            active = cfg.get("show_overlay", True) and not broker.is_paused() and (
                pending or time.time() - broker.last_activity < SHOW_SECONDS)
            if active:
                who = broker.last_client or "AI"
                self.label.config(text="⏳  Waiting for your approval…" if pending else f"🖐  {who} is controlling your PC")
                self.phase ^= 1
                color = "#2dd4bf" if self.phase else "#7c3aed"
                if pending:
                    color = "#f59e0b"
                for e in self.edges:
                    e.configure(bg=color)
                if not self.visible:
                    for w in (*self.edges, self.banner):
                        w.deiconify()
                        w.attributes("-topmost", True)
                    self.visible = True
            elif self.visible:
                for w in (*self.edges, self.banner):
                    w.withdraw()
                self.visible = False
        except Exception:
            pass
        self.root.after(500, self.tick)

    def run(self) -> None:
        self.build()
        self.root.after(500, self.tick)
        self.root.mainloop()


def start_overlay() -> None:
    if sys.platform != "win32":
        return

    def _run():
        try:
            Overlay().run()
        except Exception:
            pass  # no Tk available: the popup and tray still work

    threading.Thread(target=_run, name="workhand-overlay", daemon=True).start()
