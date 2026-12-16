# PyInstaller spec: one folder with two executables sharing the same files.
#   Workhand.exe      windowed (tray app, popup)
#   workhand-cli.exe  console  (stdio MCP for desktop AI apps, doctor, setup)
# Build:  pyinstaller packaging/workhand.spec --noconfirm
import os

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_dynamic_libs, collect_submodules

HERE = SPECPATH  # noqa: F821  (provided by PyInstaller)
ROOT = os.path.abspath(os.path.join(HERE, ".."))

datas = [(os.path.join(ROOT, "src", "workhand", "ui", "static"), "workhand/ui/static")]
binaries = []
hidden = collect_submodules("workhand")
# mcp: skip its optional CLI (needs typer, not used by Workhand)
hidden += collect_submodules("mcp", filter=lambda n: not n.startswith("mcp.cli"))
datas += collect_data_files("mcp")
for pkg in ["webview", "pystray", "pywinauto", "pycaw", "comtypes", "pynput", "uvicorn", "websockets", "send2trash"]:
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
# Windows OCR: only the WinRT namespaces Workhand uses
binaries += collect_dynamic_libs("winsdk")
hidden += ["winsdk", "winsdk.windows.media.ocr", "winsdk.windows.graphics.imaging",
           "winsdk.windows.storage.streams", "winsdk.windows.foundation", "winsdk.windows.globalization"]
hidden += ["win32gui", "win32con", "win32process", "pyautogui", "pyperclip", "mss", "psutil", "PIL", "tkinter", "httpx"]

a = Analysis(  # noqa: F821
    [os.path.join(HERE, "launcher.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["matplotlib", "numpy.tests", "pytest", "IPython", "mcp.cli", "typer"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
icon = os.path.join(HERE, "workhand.ico")

gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Workhand", console=False, icon=icon,  # noqa: F821
          version=None, upx=False)
cli = EXE(pyz, a.scripts, [], exclude_binaries=True, name="workhand-cli", console=True, icon=icon,  # noqa: F821
          upx=False)
coll = COLLECT(gui, cli, a.binaries, a.zipfiles, a.datas, name="Workhand", upx=False)  # noqa: F821
