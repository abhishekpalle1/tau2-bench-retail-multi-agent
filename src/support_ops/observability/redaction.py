"""Pure export helpers: every exported string passes through one of these.

Labels are capped at ``MAX_STRING_LENGTH``. OpenInference payloads (``input.value`` /
``output.value``) keep their full text up to ``MAX_PAYLOAD_LENGTH`` characters.
Exceptions are only ever exported as a sanitized class name.
"""

import asyncio
import re
from collections.abc import Iterable

MAX_STRING_LENGTH = 128
MAX_SEQUENCE_ITEMS = 10
# Generous bound so one oversized prompt cannot produce an unexportable span.
MAX_PAYLOAD_LENGTH = 131_072
PAYLOAD_TRUNCATION_MARKER = "…[truncated]"

_EXCEPTION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,79}$")

CANCELLED_ERROR_TYPE = "cancelled"
GENERIC_ERROR_TYPE = "exception"


def safe_error_type(exc: BaseException) -> str:
    """Sanitized exception class name; never the message, args or traceback."""
    if isinstance(exc, asyncio.CancelledError):
        return CANCELLED_ERROR_TYPE
    name = type(exc).__name__
    return name if _EXCEPTION_NAME_RE.fullmatch(name) else GENERIC_ERROR_TYPE


def cap_string(value: str) -> str:
    return value[:MAX_STRING_LENGTH]


def cap_payload(value: str) -> str:
    if len(value) <= MAX_PAYLOAD_LENGTH:
        return value
    keep = MAX_PAYLOAD_LENGTH - len(PAYLOAD_TRUNCATION_MARKER)
    return value[:keep] + PAYLOAD_TRUNCATION_MARKER


def cap_strings(values: Iterable[str]) -> tuple[str, ...]:
    capped: list[str] = []
    for value in values:
        if len(capped) == MAX_SEQUENCE_ITEMS:
            break
        capped.append(cap_string(value))
    return tuple(capped)
