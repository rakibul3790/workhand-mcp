"""MCP tool groups. Each module exposes register(mcp)."""

from . import apps, clipboard, files, input, screen, shell, system, uia, web

MODULES = [files, shell, apps, screen, input, uia, clipboard, system, web]


def register_all(mcp) -> None:
    for m in MODULES:
        m.register(mcp)
