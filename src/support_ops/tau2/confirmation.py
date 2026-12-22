"""Deterministic confirmation gate for state-changing (MUTATE) tool calls.

A mutation is executed only when code staged it, code presented its exact summary to the
user, the *next* user turn parsed as affirmative, and the Supervisor's activating decision
also flagged it as confirmed. The Supervisor flag can only block. Approvals are single-use.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from support_ops.tools.spec import ToolName


def fingerprint(tool_name: str, arguments: Mapping[str, Any]) -> str:
    return json.dumps(
        {"name": tool_name, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


@dataclass(frozen=True, slots=True)
class PendingMutation:
    tool_name: ToolName
    arguments: Mapping[str, Any]

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.tool_name.value, self.arguments)


def _items(values: Any) -> str:
    if isinstance(values, Sequence) and not isinstance(values, str):
        return ", ".join(str(value) for value in values)
    return str(values)


def _address(args: Mapping[str, Any]) -> str:
    parts = [args.get("address1"), args.get("address2"), args.get("city")]
    region = " ".join(str(part) for part in (args.get("state"), args.get("zip")) if part)
    parts.extend([region, args.get("country")])
    return ", ".join(str(part) for part in parts if part)


def describe(mutation: PendingMutation) -> str:
    """Exact, deterministic description of the staged action (no LLM involved)."""
    args = mutation.arguments
    order = args.get("order_id")
    match mutation.tool_name:
        case ToolName.CANCEL_PENDING_ORDER:
            return f"cancel pending order {order} (reason: {args.get('reason')})"
        case ToolName.MODIFY_PENDING_ORDER_ITEMS:
            return (
                f"modify pending order {order}: replace item(s) {_items(args.get('item_ids'))} "
                f"with item(s) {_items(args.get('new_item_ids'))}, settling any price "
                f"difference with payment method {args.get('payment_method_id')}"
            )
        case ToolName.MODIFY_PENDING_ORDER_ADDRESS:
            return f"change the shipping address of pending order {order} to: {_address(args)}"
        case ToolName.MODIFY_PENDING_ORDER_PAYMENT:
            return (
                f"change the payment method of pending order {order} to "
                f"{args.get('payment_method_id')}"
            )
        case ToolName.EXCHANGE_DELIVERED_ORDER_ITEMS:
            return (
                f"exchange item(s) {_items(args.get('item_ids'))} of delivered order {order} "
                f"for item(s) {_items(args.get('new_item_ids'))}, settling any price "
                f"difference with payment method {args.get('payment_method_id')}"
            )
        case ToolName.RETURN_DELIVERED_ORDER_ITEMS:
            return (
                f"return item(s) {_items(args.get('item_ids'))} of delivered order {order}, "
                f"refunding to payment method {args.get('payment_method_id')}"
            )
        case ToolName.MODIFY_USER_ADDRESS:
            return f"change the default address of user {args.get('user_id')} to: {_address(args)}"
        case _:
            return f"run {mutation.tool_name.value} with {fingerprint('', args)}"


def confirmation_prompt(mutation: PendingMutation) -> str:
    return (
        f"Before I proceed, please confirm this action: I will {describe(mutation)}. "
        'This cannot be undone once submitted. Reply "yes" to confirm, or tell me what to '
        "change."
    )


_AFFIRMATIVE_LEADS: tuple[tuple[str, ...], ...] = tuple(
    tuple(phrase.split())
    for phrase in (
        "yes",
        "yeah",
        "yep",
        "yup",
        "y",
        "sure",
        "ok",
        "okay",
        "confirm",
        "confirmed",
        "i confirm",
        "correct",
        "that's correct",
        "that is correct",
        "that's right",
        "that is right",
        "proceed",
        "please proceed",
        "go ahead",
        "please go ahead",
        "please do",
        "do it",
        "absolutely",
        "definitely",
        "affirmative",
        "sounds good",
        "that sounds good",
    )
)
# Any of these anywhere makes the turn non-affirmative. "cancel", "change" and "mistake" are
# deliberately absent: users confirm cancellations, address changes and "ordered by mistake".
_NEGATIVE_TOKENS = frozenset(
    {
        "no",
        "nope",
        "not",
        "never",
        "nevermind",
        "don't",
        "dont",
        "wait",
        "hold",
        "stop",
        "actually",
        "but",
        "however",
        "instead",
        "wrong",
        "maybe",
        "unsure",
        "hmm",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9']+")


def _tokens(text: str) -> list[str]:
    normalized = text.lower().replace("\u2019", "'").replace("\u2018", "'")
    return _TOKEN_RE.findall(normalized)


def is_affirmative(text: str) -> bool:
    """A clear "yes" with no negation or hedging anywhere in the turn."""
    tokens = _tokens(text)
    if not tokens:
        return False
    if any(token in _NEGATIVE_TOKENS or token.endswith("n't") for token in tokens):
        return False
    return any(tuple(tokens[: len(lead)]) == lead for lead in _AFFIRMATIVE_LEADS)


class GateDecision(StrEnum):
    ADMIT = "admit"
    STAGED = "staged"
    BLOCKED = "blocked"


class ConfirmationGate:
    """Single pending mutation per episode; approvals are single-use."""

    def __init__(self) -> None:
        self.pending: PendingMutation | None = None
        self.presented = False
        self.affirmed = False

    @property
    def awaiting_presentation(self) -> bool:
        return self.pending is not None and not self.presented

    @property
    def approved(self) -> bool:
        return self.pending is not None and self.presented and self.affirmed

    def clear(self) -> None:
        self.pending, self.presented, self.affirmed = None, False, False

    def stage(self, mutation: PendingMutation) -> None:
        self.pending, self.presented, self.affirmed = mutation, False, False

    def present(self) -> str:
        """Mark the staged mutation as presented and return the code-rendered prompt."""
        if self.pending is None:
            raise RuntimeError("No staged mutation to present.")
        self.presented = True
        return confirmation_prompt(self.pending)

    def observe_user_turn(self, text: str) -> None:
        """Read a new user turn. Only the turn right after the summary can approve."""
        if self.pending is None:
            return
        if self.presented and not self.affirmed and is_affirmative(text):
            self.affirmed = True
            return
        # Not affirmative, never presented, or an approval left unused for a whole turn.
        self.clear()

    def check(self, mutation: PendingMutation, *, supervisor_confirmed: bool) -> GateDecision:
        if not self.approved or self.pending is None:
            self.stage(mutation)
            return GateDecision.STAGED
        if self.pending.fingerprint != mutation.fingerprint:
            self.stage(mutation)
            return GateDecision.STAGED
        if not supervisor_confirmed:
            return GateDecision.BLOCKED
        self.clear()
        return GateDecision.ADMIT
