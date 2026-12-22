import asyncio

from support_ops.observability.redaction import (
    MAX_SEQUENCE_ITEMS,
    MAX_STRING_LENGTH,
    cap_string,
    cap_strings,
    safe_error_type,
)


def test_error_type_is_a_sanitized_class_name() -> None:
    assert safe_error_type(ValueError("message-SENTINEL")) == "ValueError"
    assert safe_error_type(asyncio.CancelledError()) == "cancelled"
    odd = type("Bad-Name", (Exception,), {})
    assert safe_error_type(odd("x")) == "exception"


def test_strings_and_sequences_are_capped() -> None:
    assert len(cap_string("x" * 1000)) == MAX_STRING_LENGTH
    assert len(cap_strings(["y" * 1000] * 50)) == MAX_SEQUENCE_ITEMS
    assert all(len(item) == MAX_STRING_LENGTH for item in cap_strings(["y" * 1000]))
