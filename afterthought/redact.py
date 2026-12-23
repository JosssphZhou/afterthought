"""Best-effort filtering for untrusted event text and JSON-like metadata."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

MASK = "[redacted]"

# These signatures are also used by the repository audit. Avoid matching
# ordinary revision hashes, identifiers or unprefixed base64 image data.
EMAIL = re.compile(r"(?i)(?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}\b")
PERSONAL_PATH = re.compile(r"(?i)(?:[a-z]:)?[/\\]{1,2}(?:users|home|volumes)[/\\]+[^\s\"'<>/\\]+")
PEM_HEADER = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
_PEM_BLOCK = re.compile(
    PEM_HEADER.pattern + r".*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)", re.DOTALL
)
CREDENTIAL_PATTERNS = (
    re.compile(
        r"\b(?:sk[-_]|xai-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-|npm_|"
        r"lin_(?:api|oauth)_)[\w-]{8,}",
        re.ASCII,
    ),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bAIza[\w-]{35}\b", re.ASCII),
    re.compile(r"\beyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]{5,}", re.ASCII),
    re.compile(r"\b\d{8,12}:[\w-]{35}\b", re.ASCII),
    re.compile(r"://[^/\s:@]+:[^/\s@]+@"),
    re.compile(r"(?i)\bbearer[ \t]+[a-z0-9._~+/=-]+"),
    re.compile(r"\bBasic[ \t]+[A-Za-z0-9+/]{12,}={0,2}\b"),
)

_FIELD = (
    r"(?:[\w.-]+[._-]|\w+(?=(?-i:[A-Z])))?"
    r"(?:api[ _-]?key|secret(?:[ _-]?key)?|passwd|password|"
    r"access[ _-]?key(?:[ _-]?id)?|private[ _-]?key|credentials?|authorization|"
    r"(?:access|refresh|auth|id|session)?[ _-]?token|cookie|session[ _-]?id)"
)
_FIELD_NAME = re.compile(_FIELD, re.IGNORECASE)
ASSIGNMENT = re.compile(
    rf"""(?im)(?<![\w.-])(?:["']?{_FIELD}["']?[ \t]*[:=][ \t]*|--{_FIELD}[ \t=]+)"""
    r"""(?P<value>\[redacted\]|"(?:\\.|[^"\\\r\n])*(?:"|$)|"""
    r"""'(?:\\.|[^'\\\r\n])*(?:'|$)|[^\s"'&;,`\]}]+)"""
)
_HEADERS = re.compile(r"(?i)\b(?:authorization|cookie|set-cookie)[ \t]*:[^\r\n]+")


def redact(text: str) -> str:
    """Remove common secrets before persisting text or sharing context."""
    text = _PEM_BLOCK.sub(MASK, text)
    text = _HEADERS.sub(MASK, text)
    for pattern in CREDENTIAL_PATTERNS:
        text = pattern.sub(MASK, text)
    text = ASSIGNMENT.sub(MASK, text)
    text = EMAIL.sub(MASK, text)
    return PERSONAL_PATH.sub("~", text)


def redact_fields(value: Any) -> Any:
    """Return a filtered copy, masking the whole value of sensitive fields."""
    if isinstance(value, Mapping):
        return {
            key: MASK
            if isinstance(key, str) and _FIELD_NAME.fullmatch(key)
            else redact_fields(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_fields(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_fields(item) for item in value)
    return redact(value) if isinstance(value, str) else value
