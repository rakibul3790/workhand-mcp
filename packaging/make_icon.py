"""Generates packaging/workhand.ico from the same artwork as the tray icon."""

from pathlib import Path

from PIL import Image

from workhand.ui.tray import make_icon

out = Path(__file__).with_name("workhand.ico")
big = make_icon().resize((256, 256), Image.LANCZOS)
big.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("wrote", out)
