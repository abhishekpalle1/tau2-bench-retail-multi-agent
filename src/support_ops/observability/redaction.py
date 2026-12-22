"""Pure privacy helpers: every exported string passes through one of these."""

import asyncio
import re
from collections.abc import Iterable

MAX_STRING_LENGTH = 128
MAX_SEQUENCE_ITEMS = 10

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


def cap_strings(values: Iterable[str]) -> tuple[str, ...]:
    capped: list[str] = []
    for value in values:
        if len(capped) == MAX_SEQUENCE_ITEMS:
            break
        capped.append(cap_string(value))
    return tuple(capped)
