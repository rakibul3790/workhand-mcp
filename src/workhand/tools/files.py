"""File tools: list, read, search, write, edit, move, copy, delete (to Recycle Bin), open."""

from __future__ import annotations

import difflib
import fnmatch
import os
import shutil
import time
from pathlib import Path

from mcp.server.fastmcp import Context

from .. import backup, config
from ..approval import broker, clean
from ..policy import Risk, Verdict, classify_path, norm

MAX_READ = 200_000
TEXT_EXT_HINT = 4096


def _p(path: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(path))).resolve(strict=False)


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            chunk = f.read(TEXT_EXT_HINT)
        return b"\x00" in chunk
    except OSError:
        return False


def _diff(old: str, new: str, name: str) -> str:
    d = difflib.unified_diff(old.splitlines(), new.splitlines(), f"{name} (before)", f"{name} (after)", lineterm="", n=2)
    text = "\n".join(d)
    return text[:5000] + ("\n... (diff truncated)" if len(text) > 5000 else "")


def register(mcp) -> None:
    @mcp.tool()
    async def list_dir(path: str, pattern: str = "*", recursive: bool = False, limit: int = 300, ctx: Context = None) -> dict:
        """List files and folders. `pattern` is a wildcard like *.png. Set recursive=true to include subfolders."""
        cfg = config.load()
        p = _p(path)
        v = classify_path(str(p), "list", cfg)
        await broker.check(ctx, "list_dir", str(p), v, f"List folder {p}")
        if not p.is_dir():
            return {"error": f"Not a folder: {p}"}
        it = p.rglob(pattern) if recursive else p.glob(pattern)
        items = []
        for child in it:
            if len(items) >= limit:
                break
            try:
                st = child.stat()
                items.append({"name": str(child.relative_to(p)), "type": "dir" if child.is_dir() else "file",
                              "size": st.st_size if child.is_file() else None,
                              "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
            except OSError:
                continue
        return clean({"folder": str(p), "count": len(items), "truncated": len(items) >= limit, "items": items})

    @mcp.tool()
    async def read_file(path: str, start_line: int = 1, max_lines: int = 2000, ctx: Context = None) -> str:
        """Read a text file. Secrets in the output are automatically hidden."""
        cfg = config.load()
        p = _p(path)
        v = classify_path(str(p), "read", cfg)
        await broker.check(ctx, "read_file", str(p), v, f"Read file {p}")
        if not p.is_file():
            return f"Not a file: {p}"
        if _is_binary(p):
            return f"{p} is a binary file ({p.stat().st_size} bytes); use file_info or open_path instead."
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        s = max(start_line, 1) - 1
        chunk = "\n".join(lines[s:s + max_lines])[:MAX_READ]
        more = "" if s + max_lines >= len(lines) else f"\n... ({len(lines) - s - max_lines} more lines; use start_line)"
        return clean(chunk + more)

    @mcp.tool()
    async def file_info(path: str, ctx: Context = None) -> dict:
        """Size, dates and type of a file or folder."""
        cfg = config.load()
        p = _p(path)
        await broker.check(ctx, "file_info", str(p), classify_path(str(p), "list", cfg), f"Info for {p}")
        if not p.exists():
            return {"exists": False, "path": str(p)}
        st = p.stat()
        return {"exists": True, "path": str(p), "type": "dir" if p.is_dir() else "file", "size": st.st_size,
                "created": time.ctime(st.st_ctime), "modified": time.ctime(st.st_mtime), "extension": p.suffix}

    @mcp.tool()
    async def search_files(root: str, name_pattern: str = "*", contains: str = "", limit: int = 100, ctx: Context = None) -> dict:
        """Find files under `root` by name wildcard, optionally only those whose text contains `contains`."""
        cfg = config.load()
        r = _p(root)
        await broker.check(ctx, "search_files", str(r), classify_path(str(r), "list", cfg), f"Search in {r} for {name_pattern} {contains!r}")
        hits = []
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if d not in ("node_modules", ".git", "__pycache__", "$Recycle.Bin")]
            for fn in filenames:
                if not fnmatch.fnmatch(fn.lower(), name_pattern.lower()):
                    continue
                fp = Path(dirpath) / fn
                if classify_path(str(fp), "read", cfg).locked:
                    continue  # never peek inside locked files during a search
                if contains:
                    try:
                        if fp.stat().st_size > 5_000_000 or _is_binary(fp):
                            continue
                        if contains.lower() not in fp.read_text(encoding="utf-8", errors="ignore").lower():
                            continue
                    except OSError:
                        continue
                hits.append(str(fp))
                if len(hits) >= limit:
                    return clean({"count": len(hits), "truncated": True, "files": hits})
        return clean({"count": len(hits), "truncated": False, "files": hits})

    @mcp.tool()
    async def write_file(path: str, content: str, append: bool = False, ctx: Context = None) -> str:
        """Create or overwrite a text file (or append). The old version is backed up first so the user can undo."""
        cfg = config.load()
        p = _p(path)
        v = classify_path(str(p), "write", cfg)
        old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() and not _is_binary(p) else ""
        new = old + content if append else content
        detail = _diff(old, new, p.name) if old else f"New file, {len(content)} characters:\n{content[:3000]}"
        await broker.check(ctx, "write_file", str(p), v, f"{'Append to' if append else 'Write'} {p}", detail, group="files_write")
        backup.before_write(str(p))
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a" if append else "w", encoding="utf-8", newline="") as f:
            f.write(content)
        return f"Saved {p} ({len(new)} chars). Undo is available in the Workhand dashboard."

    @mcp.tool()
    async def edit_file(path: str, old_text: str, new_text: str, replace_all: bool = False, ctx: Context = None) -> str:
        """Replace exact text inside a file. Fails if old_text is not found (or found more than once without replace_all)."""
        cfg = config.load()
        p = _p(path)
        if not p.is_file():
            return f"Not a file: {p}"
        old = p.read_text(encoding="utf-8", errors="replace")
        n = old.count(old_text)
        if n == 0:
            return "old_text was not found; nothing changed."
        if n > 1 and not replace_all:
            return f"old_text appears {n} times; make it unique or set replace_all=true."
        new = old.replace(old_text, new_text) if replace_all else old.replace(old_text, new_text, 1)
        await broker.check(ctx, "edit_file", str(p), classify_path(str(p), "write", cfg), f"Edit {p}",
                           _diff(old, new, p.name), group="files_write")
        backup.before_write(str(p))
        p.write_text(new, encoding="utf-8", newline="")
        return f"Edited {p} ({n if replace_all else 1} replacement)."

    @mcp.tool()
    async def make_folder(path: str, ctx: Context = None) -> str:
        """Create a folder (and any missing parents)."""
        cfg = config.load()
        p = _p(path)
        await broker.check(ctx, "make_folder", str(p), classify_path(str(p), "create", cfg), f"Create folder {p}", group="files_write")
        backup.before_write(str(p)) if not p.exists() else None
        p.mkdir(parents=True, exist_ok=True)
        return f"Folder ready: {p}"

    @mcp.tool()
    async def move_path(source: str, destination: str, ctx: Context = None) -> str:
        """Move or rename a file/folder."""
        cfg = config.load()
        s, d = _p(source), _p(destination)
        v = classify_path(str(s), "move", cfg)
        v.merge(classify_path(str(d), "write", cfg))
        await broker.check(ctx, "move_path", f"{s} -> {d}", v, f"Move {s} → {d}", group="files_write")
        backup.before_move(str(s), str(d))
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(s), str(d))
        return f"Moved to {d}"

    @mcp.tool()
    async def copy_path(source: str, destination: str, ctx: Context = None) -> str:
        """Copy a file or folder."""
        cfg = config.load()
        s, d = _p(source), _p(destination)
        v = classify_path(str(s), "read", cfg)
        v.merge(classify_path(str(d), "write", cfg))
        if v.risk < Risk.YELLOW:
            v.raise_to(Risk.YELLOW, "copies files")
        await broker.check(ctx, "copy_path", f"{s} -> {d}", v, f"Copy {s} → {d}", group="files_write")
        backup.before_write(str(d))
        d.parent.mkdir(parents=True, exist_ok=True)
        if s.is_dir():
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)
        return f"Copied to {d}"

    @mcp.tool()
    async def delete_path(path: str, ctx: Context = None) -> str:
        """Delete a file/folder by sending it to the Recycle Bin (a backup copy is kept too). Always asks the user."""
        from send2trash import send2trash

        cfg = config.load()
        p = _p(path)
        if not p.exists():
            return f"Does not exist: {p}"
        v = classify_path(str(p), "delete", cfg)
        if p.is_dir():
            count = sum(1 for _ in p.rglob("*"))
            v.raise_to(Risk.CRITICAL if count > 200 else Risk.RED, f"folder with {count} items")
        await broker.check(ctx, "delete_path", str(p), v, f"Delete {p} (to Recycle Bin)")
        backup.before_delete(str(p))
        send2trash(str(p))
        return f"Sent to Recycle Bin: {p}"

    @mcp.tool()
    async def open_path(path: str, ctx: Context = None) -> str:
        """Open a file or folder with its default Windows app (like double-clicking it)."""
        cfg = config.load()
        p = _p(path)
        risky = p.suffix.lower() in {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".js", ".jar", ".scr", ".lnk", ".reg"}
        v = classify_path(str(p), "execute" if risky else "read", cfg)
        if not risky:
            v.raise_to(Risk.YELLOW, "opens a file")
        await broker.check(ctx, "open_path", str(p), v, f"Open {p}", group=None if risky else "open")
        if hasattr(os, "startfile"):
            os.startfile(str(p))  # type: ignore[attr-defined]
        else:
            return "open_path works on Windows only."
        return f"Opened {p}"
