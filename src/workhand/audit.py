"""Append-only activity log (shared by every Workhand process) with secrets redacted."""

from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from . import config, paths
from .redact import redact_obj

_lock = threading.Lock()
MAX_LINES_KEEP = 20000


def log(event: str, **fields: Any) -> dict:
    entry = {"id": uuid.uuid4().hex[:12], "ts": time.time(), "event": event, **fields}
    entry = redact_obj(entry, config.all_secret_values())
    line = json.dumps(entry, ensure_ascii=False, default=str)
    with _lock:
        with paths.audit_file().open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    return entry


def tail(n: int = 200, since: float | None = None) -> list[dict]:
    p = paths.audit_file()
    if not p.exists():
        return []
    with _lock:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) > MAX_LINES_KEEP:
        with _lock:
            p.write_text("\n".join(lines[-MAX_LINES_KEEP:]) + "\n", encoding="utf-8")
    out = []
    for ln in lines[-n:]:
        try:
            e = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if since is None or e.get("ts", 0) > since:
            out.append(e)
    return out
