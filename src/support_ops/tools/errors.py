"""Structured tool errors returned to the calling agent (never raised into the SDK)."""

import json
from dataclasses import dataclass, field
from enum import StrEnum


class ToolErrorCode(StrEnum):
    PERMISSION_DENIED = "permission_denied"
    INVALID_ARGUMENTS = "invalid_arguments"
    BUDGET_EXHAUSTED = "budget_exhausted"
    IDENTITY_NOT_VERIFIED = "identity_not_verified"
    USER_MISMATCH = "user_mismatch"
    ORDER_NOT_INSPECTED = "order_not_inspected"
    PAYMENT_METHOD_UNVERIFIED = "payment_method_unverified"
    CONFIRMATION_REQUIRED = "confirmation_required"
    IDENTITY_LOCKED = "identity_locked"
    # τ²'s environment executed the call and reported an error (e.g. order not found).
    TOOL_FAILED = "tool_failed"


_GUIDANCE: dict[ToolErrorCode, str] = {
    ToolErrorCode.PERMISSION_DENIED: "This tool is not available to you. Report back instead.",
    ToolErrorCode.INVALID_ARGUMENTS: "Fix the arguments to match the tool schema exactly.",
    ToolErrorCode.BUDGET_EXHAUSTED: "Tool budget exhausted. Stop and report what you found.",
    ToolErrorCode.IDENTITY_NOT_VERIFIED: (
        "Verify the customer's identity first with find_user_id_by_email or "
        "find_user_id_by_name_zip."
    ),
    ToolErrorCode.USER_MISMATCH: (
        "That record does not belong to the verified customer. Do not use it."
    ),
    ToolErrorCode.ORDER_NOT_INSPECTED: (
        "Look up the order with get_order_details (Customer & Order) before changing it."
    ),
    ToolErrorCode.PAYMENT_METHOD_UNVERIFIED: (
        "Use a payment method of the verified customer, as shown by get_user_details or the "
        "order's payment history."
    ),
    ToolErrorCode.CONFIRMATION_REQUIRED: (
        "The action was staged and needs the customer's explicit confirmation. Do not retry; "
        "stop and report that confirmation is required."
    ),
    ToolErrorCode.IDENTITY_LOCKED: (
        "The customer's identity is already verified as a different user; the result is withheld."
    ),
    ToolErrorCode.TOOL_FAILED: "The tool reported an error.",
}


@dataclass(frozen=True, slots=True)
class ToolError:
    code: ToolErrorCode
    detail: str | None = None
    rejected_fields: tuple[str, ...] = field(default=())

    @property
    def message(self) -> str:
        guidance = _GUIDANCE[self.code]
        return f"{guidance} {self.detail}" if self.detail else guidance

    def to_payload(self) -> str:
        return json.dumps({"error": {"code": self.code.value, "message": self.message}})
