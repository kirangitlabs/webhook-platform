"""Read-time redaction for delivery attempt error messages."""

from __future__ import annotations

import ipaddress
import re

_URL = re.compile(r"(?i)\b(?:https?://|ftp://|www\.)[^\s<>\"']+")
_HOSTNAME = re.compile(
    r"(?i)(?<![\w@-])(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?::\d+)?"
)
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_IPV6_CANDIDATE = re.compile(r"(?<![\w:])(?:[a-f0-9]{0,4}:){2,7}[a-f0-9]{0,4}(?![\w:])", re.I)
_JWT = re.compile(
    r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"
)
_API_KEY = re.compile(r"(?i)\bwhk_[a-f0-9]{12}_[A-Za-z0-9_-]{20,}\b")
_NAMED_SECRET = re.compile(
    r"(?i)\b(authorization|api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+"
)
_LONG_TOKEN = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])")
_MAX_ERROR_MESSAGE_LENGTH = 200


def _redact_ip(match: re.Match[str]) -> str:
    try:
        ipaddress.ip_address(match.group(0))
    except ValueError:
        return match.group(0)
    return "[REDACTED_IP]"


def redact_error_message(value: str | None) -> str | None:
    """Redact network locations and credential-like strings without changing storage."""
    if value is None:
        return None

    redacted = _URL.sub("[REDACTED_URL]", value)
    redacted = _NAMED_SECRET.sub(lambda match: f"{match.group(1)}=[REDACTED]", redacted)
    redacted = _JWT.sub("[REDACTED_TOKEN]", redacted)
    redacted = _API_KEY.sub("[REDACTED_TOKEN]", redacted)
    redacted = _LONG_TOKEN.sub("[REDACTED_TOKEN]", redacted)
    redacted = _IPV4.sub(_redact_ip, redacted)
    redacted = _IPV6_CANDIDATE.sub(_redact_ip, redacted)
    redacted = _HOSTNAME.sub("[REDACTED_HOST]", redacted)
    return redacted[:_MAX_ERROR_MESSAGE_LENGTH]
