"""Risk engine. Decides how dangerous an action is before it runs.

Levels:
  GREEN     read-only, runs automatically
  YELLOW    changes something, asks once (session / always allow possible)
  RED       risky, asks every time unless an "always" rule exists
  CRITICAL  dangerous, hold-to-confirm, allow-once only

On top of the level:
  locked     hits a locked path/domain -> hold-to-confirm, allow once/session
  hard_deny  would weaken Workhand itself -> refused, no popup (self-protection)
"""

from __future__ import annotations

import ipaddress
import os
import re
import sys
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path
from urllib.parse import urlparse

from . import paths

IS_WIN = sys.platform == "win32"

# Local ports of Workhand's own dashboard(s). The AI may never reach them.
PROTECTED_PORTS: set[int] = set()


class Risk(IntEnum):
    GREEN = 0
    YELLOW = 1
    RED = 2
    CRITICAL = 3


@dataclass
class Verdict:
    risk: Risk = Risk.GREEN
    reasons: list[str] = field(default_factory=list)
    locked: bool = False
    hard_deny: bool = False

    def raise_to(self, risk: Risk, reason: str | None = None) -> None:
        if risk > self.risk:
            self.risk = risk
        if reason and reason not in self.reasons:
            self.reasons.append(reason)

    def merge(self, other: "Verdict") -> None:
        self.raise_to(other.risk)
        for r in other.reasons:
            if r not in self.reasons:
                self.reasons.append(r)
        self.locked |= other.locked
        self.hard_deny |= other.hard_deny


# ---------------------------------------------------------------- paths

def norm(p: str | os.PathLike) -> str:
    s = os.path.expandvars(os.path.expanduser(str(p)))
    try:
        s = str(Path(s).resolve(strict=False))
    except (OSError, RuntimeError):
        s = os.path.abspath(s)
    s = s.replace("\\", "/")
    return s.lower() if IS_WIN else s


_glob_cache: dict[str, re.Pattern[str]] = {}


def _glob_to_re(pattern: str) -> re.Pattern[str]:
    if pattern in _glob_cache:
        return _glob_cache[pattern]
    pat = os.path.expanduser(pattern).replace("\\", "/")
    if IS_WIN:
        pat = pat.lower()
    i, out = 0, ["^"]
    while i < len(pat):
        c = pat[i]
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append("$")
    rx = re.compile("".join(out), re.IGNORECASE if IS_WIN else 0)
    _glob_cache[pattern] = rx
    return rx


def matches_any(path_norm: str, patterns: list[str]) -> str | None:
    for p in patterns:
        rx = _glob_to_re(p)
        if rx.match(path_norm):
            return p
        # pattern like "**/.env" should also match a bare relative name
        if p.startswith("**/") and rx.match("/" + path_norm.lstrip("/")):
            return p
    return None


def _is_under(child: str, parent: str) -> bool:
    parent = parent.rstrip("/")
    return child == parent or child.startswith(parent + "/")


def _self_paths() -> list[str]:
    pkg_dir = norm(Path(__file__).resolve().parent)
    out = [norm(paths.data_dir()), pkg_dir]
    if getattr(sys, "frozen", False):
        out.append(norm(Path(sys.executable).resolve().parent))  # installed app folder
    return out


def classify_path(path: str, op: str, cfg: dict) -> Verdict:
    """op: read | list | write | create | delete | move | execute"""
    v = Verdict()
    p = norm(path)

    # Self-protection: the AI may never change Workhand's own settings, logs or code,
    # and may never read its secrets.
    for sp in _self_paths():
        if _is_under(p, sp):
            if op not in ("read", "list") or p.endswith(("/secrets.json", "/runtime.json")):
                v.hard_deny = True
                v.reasons.append("Workhand's own files are protected (self-protection)")
                return v
            v.raise_to(Risk.YELLOW, "reads Workhand's own data")

    if op in ("read", "list"):
        v.raise_to(Risk.GREEN)
    elif op in ("write", "create", "move"):
        v.raise_to(Risk.YELLOW, f"{op} file")
    elif op == "delete":
        v.raise_to(Risk.RED, "delete (goes to Recycle Bin)")
    elif op == "execute":
        v.raise_to(Risk.RED, "runs a program")

    hit = matches_any(p, cfg.get("locked_patterns", []))
    if hit and not matches_any(p, cfg.get("unlocked_patterns", [])):
        v.locked = True
        v.raise_to(Risk.RED, f"locked path ({hit}) - may contain secrets")

    sys_hit = matches_any(p, cfg.get("system_paths", []))
    if sys_hit and op not in ("read", "list"):
        v.raise_to(Risk.CRITICAL, f"system folder ({sys_hit})")

    roots = [norm(r) for r in (cfg.get("allowed_roots") or [str(Path.home())])]
    if not any(_is_under(p, r) for r in roots) and op not in ("read", "list"):
        v.raise_to(Risk.RED, "outside your allowed folders")

    return v


# ---------------------------------------------------------------- shell

_GREEN_CMDS = {
    "dir", "ls", "pwd", "cd", "echo", "whoami", "hostname", "date", "time", "ver", "where", "which",
    "ipconfig", "systeminfo", "tasklist", "tree", "findstr", "find", "sort", "more", "ping", "nslookup",
    "get-childitem", "gci", "get-location", "gl", "get-process", "gps", "get-service", "gsv", "get-date",
    "get-computerinfo", "get-item", "gi", "get-itemproperty", "test-path", "resolve-path", "measure-object",
    "select-object", "select", "where-object", "where", "sort-object", "format-table", "ft", "format-list", "fl",
    "out-string", "write-output", "write-host", "get-command", "gcm", "get-help", "get-volume", "get-disk",
    "get-netadapter", "get-netipaddress", "test-connection", "get-psdrive", "get-host", "get-filehash",
    "python", "py", "node", "npm", "git", "pip", "winget", "code",
}
# Sub-commands that are read-only for tools in _GREEN_CMDS that can also modify things.
_READONLY_SUB = {
    "python": {"--version", "-v", "-V"}, "py": {"--version", "-0", "--list"}, "node": {"--version", "-v"},
    "npm": {"--version", "-v", "ls", "list", "view", "outdated", "root"},
    "git": {"status", "log", "diff", "show", "branch", "remote", "--version", "rev-parse", "blame", "ls-files"},
    "pip": {"--version", "list", "show", "freeze"},
    "winget": {"list", "search", "show", "--version"},
    "code": {"--version", "--list-extensions"},
}

_CRITICAL_RX = [
    (r"\bformat(\.com)?\s+[a-z]:", "formats a drive"),
    (r"\bdiskpart\b", "disk partitioning"),
    (r"\bbcdedit\b", "changes boot settings"),
    (r"\breg(\.exe)?\s+(delete|add|import|load|restore)\b", "edits the registry"),
    (r"\b(remove-item|rm|ri|del|erase|rd|rmdir)\b[^\n]*(\s-r\b|-recurse|/s\b|-rf\b|-fr\b)", "recursive delete"),
    (r"\b(remove-item|rm|ri|del|erase|rd|rmdir)\b[^\n]*\s([a-z]:[\\/]?\s*$|[a-z]:[\\/]\*|[\\/]\s*$)", "deletes a drive root"),
    (r"\bcipher\s+/w", "wipes free space"),
    (r"\bvssadmin\b[^\n]*delete", "deletes shadow copies / restore points"),
    (r"\bwbadmin\b[^\n]*delete", "deletes backups"),
    (r"\b(shutdown|stop-computer|restart-computer)\b", "shuts down / restarts the PC"),
    (r"\bset-executionpolicy\b", "changes PowerShell security policy"),
    (r"\b(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b[^\n]*\|\s*(iex|invoke-expression)", "downloads and runs code"),
    (r"\b(iex|invoke-expression)\b", "runs dynamically built code"),
    (r"-enc(odedcommand)?\s+[a-z0-9+/=]{16,}", "runs a hidden (encoded) command"),
    (r"\b(takeown|icacls)\b", "changes file ownership / permissions"),
    (r"\bnetsh\b[^\n]*(advfirewall|firewall)", "changes the firewall"),
    (r"\bset-mppreference\b|\bdisablerealtimemonitoring\b", "changes Windows Defender"),
    (r"\bnet\s+(user|localgroup)\b[^\n]*(/add|/delete)", "changes user accounts"),
    (r"\bschtasks\b[^\n]*/(create|change|delete)", "changes scheduled tasks"),
    (r"\bsc(\.exe)?\s+(create|delete|config)\b", "changes Windows services"),
    (r"\b(new-service|remove-service|set-service)\b", "changes Windows services"),
    (r"\bclear-(eventlog|recyclebin)\b|\bwevtutil\s+cl\b", "erases logs / recycle bin"),
    (r"\bmkfs\b|\bdd\s+if=", "low-level disk write"),
]

_RED_RX = [
    (r"\b(winget|choco|scoop)\s+(install|uninstall|upgrade|remove)\b", "installs / removes software"),
    (r"\b(pip|pip3|npm|pnpm|yarn)\s+(install|uninstall|i|add|remove|update|upgrade)\b", "installs packages"),
    (r"\b(remove-item|rm|ri|del|erase|rd|rmdir)\b", "deletes files"),
    (r"\b(stop-process|kill|taskkill|spps)\b", "stops a process"),
    (r"\b(stop-service|start-service|restart-service|net\s+(start|stop))\b", "controls a service"),
    (r"\bset-itemproperty\b|\bnew-itemproperty\b|\bremove-itemproperty\b", "edits properties / registry"),
    (r"\bgit\s+(push|reset\s+--hard|clean|rebase|commit|checkout|merge|pull)\b", "changes a git repo"),
    (r"\bmsiexec\b|\.msi\b|\.exe\b|start-process", "runs an installer / program"),
    (r"\bsetx\b|\[environment\]::setenvironmentvariable", "changes environment variables"),
]

_YELLOW_RX = [
    (r"(?<![<>=!])>{1,2}(?!=)|\bout-file\b|\bset-content\b|\badd-content\b|\bsc\s", "writes to a file"),
    (r"\b(copy-item|cpi|copy|xcopy|robocopy|move-item|mi|move|mv|cp|ren|rename-item|rni|mkdir|md|new-item|ni)\b", "creates / moves files"),
    (r"\bpython\b|\bpy\b|\bnode\b", "runs a script"),
]

_SPLIT_RX = re.compile(r"\|\||&&|;|\||&(?!&)|\n")


def classify_shell(command: str, cfg: dict) -> Verdict:
    v = Verdict()
    c = command.strip()
    low = c.lower()
    if not c:
        return v

    for sp in _self_paths():
        if sp.lower() in low.replace("\\", "/") or "workhand" in low and ("config.json" in low or "secrets.json" in low or "runtime.json" in low or "paused" in low):
            v.hard_deny = True
            v.reasons.append("command touches Workhand's own files (self-protection)")
            return v

    for port in PROTECTED_PORTS | {int(cfg.get("dashboard_port", 8766))}:
        if re.search(rf"(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)\s*:\s*{port}\b", low):
            v.hard_deny = True
            v.reasons.append("the Workhand dashboard can only be used by you (self-protection)")
            return v

    for rx, why in _CRITICAL_RX:
        if re.search(rx, low):
            v.raise_to(Risk.CRITICAL, why)
    for rx, why in _RED_RX:
        if re.search(rx, low):
            v.raise_to(Risk.RED, why)
    for rx, why in _YELLOW_RX:
        if re.search(rx, low):
            v.raise_to(Risk.YELLOW, why)

    # Every part of a pipeline/chain must be a known read-only command to stay GREEN.
    for part in _SPLIT_RX.split(low):
        tokens = part.strip().split()
        if not tokens:
            continue
        head = os.path.basename(tokens[0].strip("&'\"")).removesuffix(".exe")
        if head not in _GREEN_CMDS:
            v.raise_to(Risk.YELLOW, f"runs '{head}'")
            continue
        if head in _READONLY_SUB:
            sub = tokens[1] if len(tokens) > 1 else ""
            if sub not in _READONLY_SUB[head]:
                v.raise_to(Risk.YELLOW, f"runs '{head} {sub}'".strip())

    # Locked paths mentioned in the command (e.g. `type .env`, `cat ~/.ssh/id_rsa`)
    for tok in re.findall(r"[\"']([^\"']+)[\"']|(\S+)", c):
        word = tok[0] or tok[1]
        if any(ch in word for ch in "/\\.") and len(word) > 1:
            pv = classify_path(word, "read", cfg)
            if pv.locked:
                v.locked = True
                v.raise_to(Risk.RED, pv.reasons[-1])
            if pv.hard_deny:
                v.hard_deny = True
                v.reasons.extend(pv.reasons)
                return v

    if v.risk == Risk.GREEN:
        v.reasons.append("read-only command")
    return v


# ---------------------------------------------------------------- urls

def _domain_matches(host: str, blocked: str) -> bool:
    host, blocked = host.lower().strip("."), blocked.lower().strip(".")
    return host == blocked or host.endswith("." + blocked)


def classify_url(url: str, cfg: dict) -> Verdict:
    v = Verdict(risk=Risk.YELLOW, reasons=["opens a web page"])
    parsed = urlparse(url if "://" in url else "https://" + url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https"):
        v.raise_to(Risk.RED, f"unusual link type '{parsed.scheme}:'")
    for b in cfg.get("blocked_domains", []):
        if b and _domain_matches(host, b):
            v.locked = True
            v.raise_to(Risk.RED, f"blocked website ({b})")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private:
            v.raise_to(Risk.RED, "local / private network address")
    except ValueError:
        if host in ("localhost",) or host.endswith(".localhost"):
            v.raise_to(Risk.RED, "local address")
    # The dashboard must never be driven by the AI.
    ports = PROTECTED_PORTS | {int(cfg.get("dashboard_port", 8766))}
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0") and parsed.port in ports:
        v.hard_deny = True
        v.reasons.append("the Workhand dashboard can only be used by you (self-protection)")
    return v


def fingerprint(tool: str, target: str) -> str:
    """Stable identity for 'always allow' rules."""
    t = " ".join(target.strip().split())
    return f"{tool}:{t.lower() if IS_WIN else t}"
