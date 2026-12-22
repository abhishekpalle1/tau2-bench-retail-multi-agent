"""Confirmation gate (architecture §5): code renders, the user approves, Supervisor can block."""

import pytest

from support_ops.tau2.confirmation import (
    ConfirmationGate,
    GateDecision,
    PendingMutation,
    is_affirmative,
)
from support_ops.tools.spec import ToolName

CANCEL = PendingMutation(
    ToolName.CANCEL_PENDING_ORDER, {"order_id": "#W2417020", "reason": "no longer needed"}
)
OTHER = PendingMutation(
    ToolName.CANCEL_PENDING_ORDER, {"order_id": "#W2417020", "reason": "ordered by mistake"}
)


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes, please go ahead.", "OK", "Confirm", "that's correct", "Sure, cancel it."],
)
def test_clear_affirmatives(text: str) -> None:
    assert is_affirmative(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no",
        "yes, but use my other card",
        "Yes... actually wait",
        "I don't think so",
        "can you cancel it?",
        "maybe",
        "what will it cost?",
    ],
)
def test_negated_hedged_or_unrelated_turns_are_not_affirmative(text: str) -> None:
    assert not is_affirmative(text)


def approved_gate(mutation: PendingMutation = CANCEL) -> ConfirmationGate:
    gate = ConfirmationGate()
    assert gate.check(mutation, supervisor_confirmed=True) is GateDecision.STAGED
    prompt = gate.present()
    assert "cancel pending order #W2417020 (reason: no longer needed)" in prompt
    gate.observe_user_turn("yes")
    assert gate.approved
    return gate


def test_approval_admits_exactly_once() -> None:
    gate = approved_gate()

    assert gate.check(CANCEL, supervisor_confirmed=True) is GateDecision.ADMIT
    assert gate.check(CANCEL, supervisor_confirmed=True) is GateDecision.STAGED


def test_supervisor_flag_can_block_but_never_approve_alone() -> None:
    unapproved = ConfirmationGate()
    assert unapproved.check(CANCEL, supervisor_confirmed=True) is GateDecision.STAGED

    gate = approved_gate()
    assert gate.check(CANCEL, supervisor_confirmed=False) is GateDecision.BLOCKED
    assert gate.approved
    assert gate.check(CANCEL, supervisor_confirmed=True) is GateDecision.ADMIT


def test_a_different_action_than_the_one_approved_is_restaged() -> None:
    gate = approved_gate()

    assert gate.check(OTHER, supervisor_confirmed=True) is GateDecision.STAGED
    assert gate.pending == OTHER
    assert not gate.approved


def test_yes_before_the_summary_was_shown_does_not_approve() -> None:
    gate = ConfirmationGate()
    gate.check(CANCEL, supervisor_confirmed=True)

    gate.observe_user_turn("yes")

    assert gate.pending is None
    assert not gate.approved


def test_non_affirmative_reply_or_unused_approval_is_cleared() -> None:
    declined = ConfirmationGate()
    declined.check(CANCEL, supervisor_confirmed=True)
    declined.present()
    declined.observe_user_turn("no, keep it")
    assert declined.pending is None

    stale = approved_gate()
    stale.observe_user_turn("yes")
    assert stale.pending is None


def test_present_without_a_staged_action_is_a_programming_error() -> None:
    with pytest.raises(RuntimeError):
        ConfirmationGate().present()
