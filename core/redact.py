"""Sanitize action parameters and related payloads before they are persisted.

Audit logs and task state keep structural metadata (keys, selectors, URLs,
window identifiers) while replacing secrets and raw user-entered values with
a stable redaction marker.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

REDACTED = "[REDACTED]"

_SENSITIVE_KEY = re.compile(
    r"(pass(word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|"
    r"auth(orization)?|credential|cookie|session|private[_-]?key|"
    r"client[_-]?secret|refresh[_-]?token)",
    re.IGNORECASE,
)

# Raw user-entered or script payloads. Selectors, URLs, and window ids stay.
_CONTENT_KEYS = {
    "value", "text", "content", "body", "payload", "expression",
    "statement", "password", "secret", "token",
}

_SENSITIVE_QUERY = re.compile(
    r"^(pass(word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|"
    r"auth|authorization|code|session)$",
    re.IGNORECASE,
)

_INLINE_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization)"
    r"\s*[:=]\s*([^\s,;]+)"
)


def _key_is_sensitive(key: str) -> bool:
    return bool(_SENSITIVE_KEY.search(key)) or key.lower() in _CONTENT_KEYS


def _sanitize_url(value: str) -> str:
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    if not parts.scheme or not parts.netloc:
        return value
    if not parts.query:
        return value
    redacted_pairs = []
    changed = False
    for name, val in parse_qsl(parts.query, keep_blank_values=True):
        if _SENSITIVE_QUERY.match(name) or _SENSITIVE_KEY.search(name):
            redacted_pairs.append((name, REDACTED))
            changed = True
        else:
            redacted_pairs.append((name, val))
    if not changed:
        return value
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(redacted_pairs), parts.fragment))


def _sanitize_string(value: str, *, key: str | None = None) -> str:
    if key and _key_is_sensitive(key):
        return REDACTED
    if key and key.lower() in {"url", "href"}:
        return _sanitize_url(value)
    if "://" in value:
        return _sanitize_url(value)
    return _INLINE_SECRET.sub(lambda m: f"{m.group(1)}={REDACTED}", value)


def redact_value(obj: Any, *, key: str | None = None, action: str | None = None) -> Any:
    """Return a deep-copied, persistence-safe version of *obj*."""
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return _sanitize_string(obj, key=key)
    if isinstance(obj, dict):
        out = {}
        for child_key, child_val in obj.items():
            name = str(child_key)
            if _key_is_sensitive(name):
                out[child_key] = REDACTED
            else:
                out[child_key] = redact_value(child_val, key=name, action=action)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_value(item, key=key, action=action) for item in obj]
    return str(obj)


def redact_params(params: Any, *, action: str | None = None) -> Any:
    """Sanitize action parameters for audit/state persistence."""
    if params is None:
        return {}
    return redact_value(params, action=action)
