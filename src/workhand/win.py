"""Thin Windows helpers. All imports are lazy so the package still imports on other OSes."""

from __future__ import annotations

import sys

IS_WIN = sys.platform == "win32"


class NotOnWindows(RuntimeError):
    pass


def require_windows() -> None:
    if not IS_WIN:
        raise NotOnWindows("This tool works on Windows 10/11 only.")


def list_windows() -> list[dict]:
    """Visible top-level windows: handle, title, process, rect."""
    require_windows()
    import psutil
    import win32gui
    import win32process

    out: list[dict] = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title.strip():
            return
        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
        except Exception:
            return
        if r - l < 40 or b - t < 30:
            return
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            proc = psutil.Process(pid).name()
        except Exception:
            pid, proc = 0, "?"
        out.append({"handle": hwnd, "title": title, "process": proc, "pid": pid,
                    "rect": [l, t, r, b], "minimized": bool(win32gui.IsIconic(hwnd))})

    win32gui.EnumWindows(cb, None)
    return out


def foreground_title() -> str:
    require_windows()
    import win32gui

    return win32gui.GetWindowText(win32gui.GetForegroundWindow())


def title_at_point(x: int, y: int) -> str:
    require_windows()
    import win32gui

    hwnd = win32gui.WindowFromPoint((x, y))
    root = win32gui.GetAncestor(hwnd, 2)  # GA_ROOT
    return win32gui.GetWindowText(root or hwnd)


def focus_window(handle: int) -> None:
    require_windows()
    import win32con
    import win32gui

    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(handle)
    except Exception:
        # Windows blocks focus stealing; an Alt key tap unlocks it.
        import pyautogui

        pyautogui.press("alt")
        win32gui.SetForegroundWindow(handle)


def window_action(handle: int, action: str) -> None:
    require_windows()
    import win32con
    import win32gui

    cmds = {
        "minimize": win32con.SW_MINIMIZE,
        "maximize": win32con.SW_MAXIMIZE,
        "restore": win32con.SW_RESTORE,
    }
    if action == "close":
        win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)
    elif action in cmds:
        win32gui.ShowWindow(handle, cmds[action])
    else:
        raise ValueError(f"unknown window action: {action}")


def is_protected_title(title: str, blackout_titles: list[str]) -> bool:
    t = (title or "").lower()
    return any(b.lower() in t for b in blackout_titles if b)
