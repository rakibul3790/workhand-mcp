"""Entry point for the packaged app.

Workhand.exe       -> windowed app (tray + dashboard), or `Workhand.exe popup` for the approval window
workhand-cli.exe   -> console tool: `stdio` for AI desktop apps, `doctor`, `setup`, ...
"""

import os
import sys

# The windowed exe has no console: give print()/logging somewhere harmless to write.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from workhand.cli import main  # noqa: E402

main()
