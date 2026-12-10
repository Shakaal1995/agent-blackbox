"""Scrub secrets before a session leaves your machine (HTML/JSON exports).

Session logs routinely contain API keys the agent printed, `.env` contents it
read, and tokens in curl commands. Exports redact these by default;
`--no-redact` turns it off for local use.
"""

from __future__ import annotations

import re

_PATTERNS = [
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{60,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{30,}\b"),
    re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{32,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)((?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*['\"]?)[^\s'\"]{8,}"),
    re.compile(r"(?i)(authorization:\s*(?:bearer|basic)\s+)[A-Za-z0-9._\-+/=]{12,}"),
    re.compile(r"((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://[^\s:/@]+:)[^\s@/]+(@)"),
]


def _replace(m: re.Match) -> str:
    # group 1 is a prefix to keep, group 2 (if any) a suffix to keep
    g = m.re.groups
    if g == 0:
        return "[REDACTED]"
    return m.group(1) + "[REDACTED]" + (m.group(2) or "" if g >= 2 else "")


def redact(text: str) -> str:
    if not text:
        return text
    for rx in _PATTERNS:
        text = rx.sub(_replace, text)
    return text


def redact_obj(v):
    if isinstance(v, str):
        return redact(v)
    if isinstance(v, list):
        return [redact_obj(x) for x in v]
    if isinstance(v, dict):
        return {k: redact_obj(x) for k, x in v.items()}
    return v
