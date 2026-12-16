"""Approval popup window (pywebview). Started as its own process: python -m workhand.ui.popup

The URL (with the per-run UI token) comes from the WORKHAND_POPUP_URL environment variable.
"""

from __future__ import annotations

import os
import sys


class _Api:
    def __init__(self) -> None:
        self.window = None

    def close(self) -> None:
        if self.window:
            self.window.destroy()


def main() -> None:
    url = os.environ.get("WORKHAND_POPUP_URL")
    if not url:
        print("WORKHAND_POPUP_URL missing", file=sys.stderr)
        sys.exit(2)
    import webview

    api = _Api()
    w = webview.create_window(
        "Workhand · Approval needed", url, js_api=api, width=560, height=720, min_size=(460, 560),
        on_top=True, resizable=True, background_color="#0b0d12",
    )
    api.window = w
    webview.start(private_mode=True)


if __name__ == "__main__":
    main()
