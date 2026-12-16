"""Workhand settings (config.json) and secrets (secrets.json).

The AI has no tool that can change either file. Only the user can, from the
local dashboard or by editing the files by hand.
"""

from __future__ import annotations

import json
import secrets as _secrets
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from . import paths

_lock = threading.RLock()

DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    # Folders the AI may work in without an extra "outside allowed folders" warning.
    # Empty list means: the user's home folder.
    "allowed_roots": [],
    # Paths/patterns that are LOCKED. Touching them always needs a hold-to-confirm
    # approval, and output from them is still redacted.
    "locked_patterns": [
        "~/.ssh/**", "~/.aws/**", "~/.gnupg/**", "~/.azure/**", "~/.kube/**", "~/.docker/config.json",
        "**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/*.pfx", "**/*.p12", "**/id_rsa*", "**/id_ed25519*",
        "**/credentials*", "**/*secret*", "**/*.kdbx", "**/wallet.dat", "**/.git-credentials", "**/.npmrc", "**/.pypirc",
        "**/Login Data*", "**/Cookies*", "**/Local State", "**/Web Data*",
    ],
    # Patterns the user has explicitly unlocked from the dashboard.
    "unlocked_patterns": [],
    # Writing/deleting here is CRITICAL (hold-to-confirm, allow-once only).
    "system_paths": [
        "C:/Windows/**", "C:/Program Files/**", "C:/Program Files (x86)/**", "C:/ProgramData/**",
        "C:/Boot/**", "C:/Recovery/**", "C:/System Volume Information/**",
    ],
    # Websites the AI may not open without a locked approval.
    "blocked_domains": [],
    # Window titles that are blacked out in every screenshot.
    "screen_blackout_titles": ["Workhand", "KeePass", "Bitwarden", "1Password", "LastPass", "Dashlane", "Password Manager"],
    "approval_timeout_sec": 120,
    "max_actions_per_minute": 90,
    "dashboard_port": 8766,
    # Visible mode: the AI may only work through the screen, mouse and keyboard (you see everything).
    # Background tools (PowerShell, silent file changes, installs, downloads) are refused.
    "visible_mode": True,
    # Show the "AI is working" border + banner with a Stop button.
    "show_overlay": True,
    "theme": "dark",
    "remote": {
        "enabled": False,
        "port": 8765,
        # "relay"      = Workhand Relay: permanent address, zero setup (default)
        # "cloudflare" = named tunnel on your own domain (permanent address)
        # "ngrok"      = ngrok free static domain (permanent address)
        # "quick"      = temporary trycloudflare address (changes every start)
        "provider": "relay",
        "relay_url": "wss://relay.pebion.com/agent",
        "public_hostname": "",
        "auto_off_minutes": 0,
        # Turn the public tunnel on automatically when the Workhand app starts.
        "start_with_app": True,
    },
    # Saved "always allow" rules: {"tool": str, "fingerprint": str, "created": float}
    "rules": [],
}

DEFAULT_SECRETS: dict[str, Any] = {
    "access_key": "",
    "cloudflare_tunnel_token": "",
    # Identity of this PC on the Workhand Relay (created on first use).
    "device_id": "",
    "device_secret": "",
}


def _read_json(p: Path, default: dict) -> dict:
    if not p.exists():
        return deepcopy(default)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return deepcopy(default)
    merged = deepcopy(default)
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    return merged


def _write_json(p: Path, data: dict) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def load() -> dict:
    with _lock:
        cfg = _read_json(paths.config_file(), DEFAULT_CONFIG)
        if not paths.config_file().exists():
            _write_json(paths.config_file(), cfg)
        return cfg


def save(cfg: dict) -> None:
    with _lock:
        _write_json(paths.config_file(), cfg)


def update(**changes) -> dict:
    with _lock:
        cfg = load()
        for k, v in changes.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
        save(cfg)
        return cfg


def new_access_key() -> str:
    return "wh_" + _secrets.token_urlsafe(32)


def load_secrets() -> dict:
    with _lock:
        s = _read_json(paths.secrets_file(), DEFAULT_SECRETS)
        changed = False
        if not s.get("access_key"):
            s["access_key"] = new_access_key()
            changed = True
        if not s.get("device_id"):
            s["device_id"] = "".join(_secrets.choice("abcdefghijkmnpqrstuvwxyz23456789") for _ in range(20))
            s["device_secret"] = _secrets.token_urlsafe(32)
            changed = True
        if changed:
            _write_json(paths.secrets_file(), s)
        return s


def save_secrets(s: dict) -> None:
    with _lock:
        _write_json(paths.secrets_file(), s)


def rotate_access_key() -> str:
    with _lock:
        s = load_secrets()
        s["access_key"] = new_access_key()
        save_secrets(s)
        return s["access_key"]


def all_secret_values() -> list[str]:
    """Values that must never appear in any output."""
    s = load_secrets()
    return [v for v in s.values() if isinstance(v, str) and len(v) >= 6]


def add_rule(tool: str, fingerprint: str) -> None:
    with _lock:
        cfg = load()
        if not any(r["tool"] == tool and r["fingerprint"] == fingerprint for r in cfg["rules"]):
            cfg["rules"].append({"tool": tool, "fingerprint": fingerprint, "created": time.time()})
            save(cfg)


def remove_rule(index: int) -> None:
    with _lock:
        cfg = load()
        if 0 <= index < len(cfg["rules"]):
            cfg["rules"].pop(index)
            save(cfg)
