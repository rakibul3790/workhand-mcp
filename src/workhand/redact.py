"""Scrub secrets out of anything that leaves Workhand (tool output, logs, popups)."""

from __future__ import annotations

import re

_PATTERNS: list[re.Pattern[str]] = [
    # Provider-specific keys
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"glpat-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{20,}"),
    re.compile(r"wh_[A-Za-z0-9_\-]{30,}"),  # Workhand's own access keys
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]

# key=value / "key": "value" style assignments with secret-looking names
_ASSIGN = re.compile(
    r"(?i)\b([A-Za-z0-9_\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|access[_\-]?key|"
    r"private[_\-]?key|auth|credential|cookie|session)[A-Za-z0-9_\-]*)"
    r"(\s*[:=]\s*[\"']?)([^\s\"',;]{4,})"
)

# URLs with embedded credentials: https://user:pass@host
_URL_CREDS = re.compile(r"(?i)\b([a-z][a-z0-9+.\-]*://[^\s:/@]+:)([^\s@/]+)(@)")

MASK = "[REDACTED]"


def redact(text: str, extra_secrets: list[str] | None = None) -> str:
    if not text:
        return text
    out = text
    for s in extra_secrets or []:
        if s and len(s) >= 6:
            out = out.replace(s, MASK)
    for pat in _PATTERNS:
        out = pat.sub(MASK, out)
    out = _URL_CREDS.sub(lambda m: m.group(1) + MASK + m.group(3), out)
    out = _ASSIGN.sub(lambda m: m.group(1) + m.group(2) + MASK, out)
    return out


def redact_obj(obj, extra_secrets: list[str] | None = None):
    """Recursively redact strings inside dicts/lists."""
    if isinstance(obj, str):
        return redact(obj, extra_secrets)
    if isinstance(obj, dict):
        return {k: redact_obj(v, extra_secrets) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, extra_secrets) for v in obj]
    return obj
