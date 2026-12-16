"""Where Workhand keeps its own data. Nothing here ever goes into the repo."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    override = os.environ.get("WORKHAND_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "Workhand"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "workhand"
    base.mkdir(parents=True, exist_ok=True)
    return base


def config_file() -> Path:
    return data_dir() / "config.json"


def secrets_file() -> Path:
    """Access key and tunnel token live here, separate from config.json."""
    return data_dir() / "secrets.json"


def audit_file() -> Path:
    return data_dir() / "audit.jsonl"


def undo_file() -> Path:
    return data_dir() / "undo.jsonl"


def backups_dir() -> Path:
    p = data_dir() / "backups"
    p.mkdir(parents=True, exist_ok=True)
    return p


def pause_flag() -> Path:
    """If this file exists, every Workhand process refuses all actions (kill switch)."""
    return data_dir() / "PAUSED"


def runtime_file() -> Path:
    return data_dir() / "runtime.json"
