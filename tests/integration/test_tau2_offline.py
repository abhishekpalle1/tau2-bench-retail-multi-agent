"""Offline end-to-end runs on τ²'s native retail environment (no LLM, no network).

A scripted runtime plays the agents; every admitted tool call goes through the real
``ToolRegistry`` and ``SupportOpsAgent`` adapter and is executed by τ²'s ``Environment``.
The final database hash must equal the one τ² derives by replaying the task's reference
actions, which is exactly how τ² scores the DB component of a retail task.
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import pytest

pytest.importorskip("tau2", reason="tau2-bench is not installed")

from tau2.data_model.message import AssistantMessage, UserMessage
from tau2.domains.retail.environment import get_environment, get_tasks

from scripted_runtime import ScriptedRuntime, reply, route
from support_ops.agents.contracts import NextStep
from support_ops.agents.runtime import AgentRuntime
from support_ops.tau2.agent_adapter import SupportOpsAgent, SupportOpsAgentState
from support_ops.tau2.context import Tau2RetailContext
from support_ops.tools.spec import AgentName

GREETING = "Hi! How can I help you today?"
MAX_MESSAGES_PER_TURN = 20


def reference_hash(task_id: str) -> str:
    """τ²'s target DB state: the task's reference actions replayed on a fresh environment."""
    task = next(task for task in get_tasks(None) if task.id == task_id)
    assert task.initial_state is None
    env = get_environment()
    for action in task.evaluation_criteria.actions:
        env.make_tool_call(action.name, requestor=action.requestor, **action.arguments)
    return str(env.get_db_hash())


class Episode:
    def __init__(self, runtime: ScriptedRuntime) -> None:
        @asynccontextmanager
        async def factory(_: Tau2RetailContext) -> AsyncIterator[AgentRuntime]:
            yield runtime

        self.runtime = runtime
        self.env = get_environment()
        self.initial_hash = self.env.get_db_hash()
        self.agent = SupportOpsAgent(
            tools=self.env.get_tools(),
            domain_policy=self.env.get_policy(),
            runtime_factory=factory,
            response_timeout=30,
        )
        self.state: SupportOpsAgentState = self.agent.get_init_state(
            [AssistantMessage(role="assistant", content=GREETING)]
        )
        self.executed: list[str] = []

    def say(self, text: str) -> str:
        """One user turn, as τ²'s orchestrator runs it: tool calls go to the environment."""
        message: Any = UserMessage(role="user", content=text)
        for _ in range(MAX_MESSAGES_PER_TURN):
            reply_message, self.state = self.agent.generate_next_message(message, self.state)
            reply_message.validate()
            if not reply_message.is_tool_call():
                return str(reply_message.content)
            [call] = reply_message.tool_calls
            self.executed.append(call.name)
            message = self.env.get_response(call)
        raise AssertionError("The turn did not finish.")


@contextmanager
def episode(runtime: ScriptedRuntime) -> Iterator[Episode]:
    run = Episode(runtime)
    try:
        yield run
    finally:
        run.agent.stop()


def test_task_0_exchange_matches_the_reference_database_state() -> None:
    exchange = (
        "exchange_delivered_order_items",
        {
            "order_id": "#W2378156",
            "item_ids": ["1151293680", "4983901480"],
            "new_item_ids": ["7706410293", "7747408585"],
            "payment_method_id": "credit_card_9513926",
        },
    )
    runtime = ScriptedRuntime().script(
        route(NextStep.CUSTOMER_ORDER, "Authenticate the customer and inspect the order."),
        route(NextStep.CATALOG_PRICING, "Find the requested replacement variants."),
        route(NextStep.ORDER_FULFILLMENT, "Exchange the two items."),
        route(NextStep.ORDER_FULFILLMENT, "Execute the confirmed exchange.", confirmed=True),
        reply("Your exchange has been submitted."),
    )
    runtime.plan(
        AgentName.CUSTOMER_ORDER,
        [
            (
                "find_user_id_by_name_zip",
                {"first_name": "Yusuf", "last_name": "Rossi", "zip": "19122"},
            ),
            ("get_user_details", {"user_id": "yusuf_rossi_9620"}),
            ("get_order_details", {"order_id": "#W2378156"}),
        ],
    )
    runtime.plan(
        AgentName.CATALOG_PRICING,
        [
            ("get_product_details", {"product_id": "1656367028"}),
            ("get_product_details", {"product_id": "4896585277"}),
        ],
    )
    runtime.plan(AgentName.ORDER_FULFILLMENT, [exchange], [exchange])

    with episode(runtime) as run:
        prompt = run.say(
            "I'm Yusuf Rossi, zip 19122. I want to exchange the keyboard and thermostat "
            "from order #W2378156."
        )
        assert prompt.startswith("Before I proceed, please confirm this action")
        assert run.env.get_db_hash() == run.initial_hash

        assert run.say("Yes, please go ahead.") == "Your exchange has been submitted."

        assert run.executed.count("exchange_delivered_order_items") == 1
        assert run.env.get_db_hash() == reference_hash("0")
        assert run.env.get_db_hash() != run.initial_hash
        assert runtime.drained()


def cancel_runtime(*, user_agrees: bool) -> ScriptedRuntime:
    cancel = ("cancel_pending_order", {"order_id": "#W2417020", "reason": "no longer needed"})
    # When the user declines, the scripted Supervisor still (wrongly) claims confirmation:
    # the deterministic gate must re-stage and ask again instead of executing.
    runtime = ScriptedRuntime().script(
        route(NextStep.CUSTOMER_ORDER, "Authenticate the customer and inspect the order."),
        route(NextStep.ORDER_FULFILLMENT, "Cancel the order: no longer needed."),
        route(NextStep.ORDER_FULFILLMENT, "Execute the confirmed cancel.", confirmed=True),
    )
    if user_agrees:
        runtime.script(reply("Done."))
    runtime.plan(
        AgentName.CUSTOMER_ORDER,
        [
            (
                "find_user_id_by_name_zip",
                {"first_name": "Emma", "last_name": "Smith", "zip": "10192"},
            ),
            ("get_user_details", {"user_id": "emma_smith_8564"}),
            ("get_order_details", {"order_id": "#W2417020"}),
        ],
    )
    runtime.plan(AgentName.ORDER_FULFILLMENT, [cancel], [cancel])
    return runtime


def test_task_69_cancel_matches_the_reference_database_state() -> None:
    with episode(cancel_runtime(user_agrees=True)) as run:
        run.say("Emma Smith, 10192. Please cancel order #W2417020, I no longer need it.")
        assert run.say("yes") == "Done."

        assert run.executed[-1] == "cancel_pending_order"
        assert run.env.get_db_hash() == reference_hash("69")


def test_declined_cancel_is_never_executed_even_if_the_supervisor_claims_consent() -> None:
    with episode(cancel_runtime(user_agrees=False)) as run:
        first = run.say("Emma Smith, 10192. Please cancel order #W2417020, I no longer need it.")
        second = run.say("No, wait. Keep it.")

        assert second == first
        assert second.startswith("Before I proceed, please confirm this action")
        assert "cancel_pending_order" not in run.executed
        assert run.env.get_db_hash() == run.initial_hash
