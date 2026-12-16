"""Backup-first + Undo.

Before Workhand overwrites, moves or deletes anything, it records how to undo it:
  overwrite -> copy of the old file in backups/
  create    -> remember the new path (undo = send it to the Recycle Bin)
  move      -> remember source and destination
  delete    -> file goes to the Recycle Bin, plus a copy in backups/ when small enough
"""

from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import paths

_lock = threading.Lock()
COPY_LIMIT_BYTES = 500 * 1024 * 1024  # don't duplicate files/folders bigger than this


def _size(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    total = 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
                if total > COPY_LIMIT_BYTES:
                    break
        except OSError:
            pass
    return total


def _snapshot(src: Path, op_id: str) -> str | None:
    if not src.exists() or _size(src) > COPY_LIMIT_BYTES:
        return None
    dest_dir = paths.backups_dir() / time.strftime("%Y%m%d") / op_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / src.name
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        shutil.copy2(src, dest)
    return str(dest)


def _record(entry: dict) -> dict:
    with _lock:
        with paths.undo_file().open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def before_write(target: str) -> dict:
    """Call before writing a file. Returns the undo record."""
    t = Path(target)
    op_id = uuid.uuid4().hex[:12]
    if t.exists():
        return _record({"id": op_id, "ts": time.time(), "kind": "overwrite", "path": str(t),
                        "backup": _snapshot(t, op_id), "undone": False})
    return _record({"id": op_id, "ts": time.time(), "kind": "create", "path": str(t), "undone": False})


def before_move(src: str, dst: str) -> dict:
    op_id = uuid.uuid4().hex[:12]
    d = Path(dst)
    backup = _snapshot(d, op_id) if d.exists() and d.is_file() else None
    return _record({"id": op_id, "ts": time.time(), "kind": "move", "src": src, "dst": dst,
                    "dst_backup": backup, "undone": False})


def before_delete(target: str) -> dict:
    op_id = uuid.uuid4().hex[:12]
    t = Path(target)
    return _record({"id": op_id, "ts": time.time(), "kind": "delete", "path": str(t),
                    "backup": _snapshot(t, op_id), "undone": False})


def history(n: int = 100) -> list[dict]:
    p = paths.undo_file()
    if not p.exists():
        return []
    items = []
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            items.append(json.loads(ln))
        except json.JSONDecodeError:
            pass
    # latest state per id
    latest: dict[str, dict] = {}
    for it in items:
        latest[it["id"]] = it
    return sorted(latest.values(), key=lambda x: x["ts"], reverse=True)[:n]


def undo(op_id: str) -> str:
    """Only callable from the dashboard (the user), never by the AI."""
    from send2trash import send2trash

    rec = next((h for h in history(10000) if h["id"] == op_id), None)
    if not rec:
        return "Not found"
    if rec.get("undone"):
        return "Already undone"
    kind = rec["kind"]
    if kind == "overwrite":
        if not rec.get("backup"):
            return "No backup copy (file was too large)"
        shutil.copy2(rec["backup"], rec["path"])
    elif kind == "create":
        if Path(rec["path"]).exists():
            send2trash(rec["path"])
    elif kind == "move":
        if Path(rec["dst"]).exists():
            shutil.move(rec["dst"], rec["src"])
        if rec.get("dst_backup"):
            shutil.copy2(rec["dst_backup"], rec["dst"])
    elif kind == "delete":
        if not rec.get("backup"):
            return "Restore it from the Recycle Bin (too large for a Workhand copy)"
        b = Path(rec["backup"])
        if b.is_dir():
            shutil.copytree(b, rec["path"], dirs_exist_ok=True)
        else:
            Path(rec["path"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(b, rec["path"])
    rec = dict(rec, undone=True, undone_ts=time.time())
    _record(rec)
    return "Undone"
