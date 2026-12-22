"""Deterministic registry guards and state capture (architecture §4), via ``invoke``."""

import json
from typing import Any

import pytest

from support_ops.tau2.context import Tau2RetailContext
from support_ops.tools.catalog import build_tool_registry
from support_ops.tools.errors import ToolErrorCode
from support_ops.tools.registry import Activation, Admission, ToolRegistry
from support_ops.tools.spec import AgentName, ToolDisposition

USER = "yusuf_rossi_9620"
OTHER_USER = "emma_smith_8564"
ORDER = "#W2378156"
CARD = "credit_card_9513926"
EXCHANGE = {
    "order_id": ORDER,
    "item_ids": ["1151293680"],
    "new_item_ids": ["7706410293"],
    "payment_method_id": CARD,
}


def order_json(order_id: str = ORDER, user_id: str = USER, payment: str = CARD) -> str:
    return json.dumps(
        {
            "order_id": order_id,
            "user_id": user_id,
            "status": "delivered",
            "items": [{"item_id": "1151293680"}],
            "payment_history": [{"payment_method_id": payment}],
        }
    )


class FakeEnv:
    """Stands in for τ²: canned ``(content, error)`` per tool, recording executed calls."""

    def __init__(self, **responses: tuple[str, bool]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, admission: Admission) -> tuple[str, bool]:
        name = admission.spec.name.value
        self.calls.append((name, admission.arguments))
        return self.responses.get(name, ("{}", False))


class Harness:
    def __init__(self, env: FakeEnv) -> None:
        self.registry: ToolRegistry = build_tool_registry()
        self.context = Tau2RetailContext(policy="")
        self.env = env

    async def call(
        self,
        agent: AgentName,
        tool: str,
        arguments: dict[str, Any] | str,
        *,
        activation: Activation | None = None,
        confirmed: bool = False,
    ) -> tuple[str, Activation]:
        active = activation or Activation(agent=agent, budget=4, supervisor_confirmed=confirmed)
        raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
        text = await self.registry.invoke(active, self.context, tool, raw, self.env)
        return text, active

    async def verify(self, user_id: str = USER) -> None:
        self.env.responses["find_user_id_by_name_zip"] = (user_id, False)
        await self.call(
            AgentName.CUSTOMER_ORDER,
            "find_user_id_by_name_zip",
            {"first_name": "Yusuf", "last_name": "Rossi", "zip": "19122"},
        )

    async def inspect(self, content: str | None = None) -> None:
        self.env.responses["get_order_details"] = (content or order_json(), False)
        await self.call(AgentName.CUSTOMER_ORDER, "get_order_details", {"order_id": ORDER})


def error_code(text: str) -> str:
    return str(json.loads(text)["error"]["code"])


def last_disposition(activation: Activation) -> ToolDisposition:
    return activation.records[-1].disposition


@pytest.mark.asyncio
async def test_identity_is_required_before_account_tools_and_mutations() -> None:
    harness = Harness(FakeEnv())

    for agent, tool, args in [
        (AgentName.CUSTOMER_ORDER, "get_user_details", {"user_id": USER}),
        (AgentName.CUSTOMER_ORDER, "get_order_details", {"order_id": ORDER}),
        (AgentName.ORDER_FULFILLMENT, "exchange_delivered_order_items", EXCHANGE),
    ]:
        text, activation = await harness.call(agent, tool, args)
        assert error_code(text) == ToolErrorCode.IDENTITY_NOT_VERIFIED
        assert last_disposition(activation) is ToolDisposition.DENIED
    assert harness.env.calls == []


@pytest.mark.asyncio
async def test_identity_is_captured_from_the_lookup_and_then_locked() -> None:
    harness = Harness(FakeEnv())
    await harness.verify(USER)
    assert harness.context.verified_user_id == USER

    harness.env.responses["find_user_id_by_email"] = (OTHER_USER, False)
    text, activation = await harness.call(
        AgentName.CUSTOMER_ORDER, "find_user_id_by_email", {"email": "emma@example.com"}
    )

    assert error_code(text) == ToolErrorCode.IDENTITY_LOCKED
    assert OTHER_USER not in text
    assert last_disposition(activation) is ToolDisposition.WITHHELD
    assert harness.context.verified_user_id == USER


@pytest.mark.asyncio
async def test_user_ids_must_match_the_verified_customer() -> None:
    harness = Harness(FakeEnv())
    await harness.verify()

    text, _ = await harness.call(
        AgentName.CUSTOMER_ORDER, "get_user_details", {"user_id": OTHER_USER}
    )

    assert error_code(text) == ToolErrorCode.USER_MISMATCH
    assert [name for name, _ in harness.env.calls] == ["find_user_id_by_name_zip"]


@pytest.mark.asyncio
async def test_orders_outside_the_customers_list_are_refused() -> None:
    profile = {"user_id": USER, "orders": [ORDER], "payment_methods": {CARD: {}}}
    harness = Harness(FakeEnv(get_user_details=(json.dumps(profile), False)))
    await harness.verify()
    await harness.call(AgentName.CUSTOMER_ORDER, "get_user_details", {"user_id": USER})

    text, _ = await harness.call(
        AgentName.CUSTOMER_ORDER, "get_order_details", {"order_id": "#W9999999"}
    )

    assert error_code(text) == ToolErrorCode.USER_MISMATCH
    assert harness.context.state.known_payment_method_ids == {CARD}


@pytest.mark.asyncio
async def test_another_customers_order_details_are_withheld() -> None:
    harness = Harness(FakeEnv())
    await harness.verify()

    harness.env.responses["get_order_details"] = (order_json(user_id=OTHER_USER), False)
    text, activation = await harness.call(
        AgentName.CUSTOMER_ORDER, "get_order_details", {"order_id": ORDER}
    )

    assert error_code(text) == ToolErrorCode.USER_MISMATCH
    assert OTHER_USER not in text
    assert last_disposition(activation) is ToolDisposition.WITHHELD
    assert harness.context.inspected_order_ids == frozenset()


@pytest.mark.asyncio
async def test_orders_must_be_inspected_before_they_are_changed() -> None:
    harness = Harness(FakeEnv())
    await harness.verify()

    text, _ = await harness.call(
        AgentName.ORDER_FULFILLMENT, "exchange_delivered_order_items", EXCHANGE
    )

    assert error_code(text) == ToolErrorCode.ORDER_NOT_INSPECTED


@pytest.mark.asyncio
async def test_payment_methods_must_belong_to_the_verified_customer() -> None:
    harness = Harness(FakeEnv())
    await harness.verify()
    await harness.inspect()

    text, _ = await harness.call(
        AgentName.ORDER_FULFILLMENT,
        "exchange_delivered_order_items",
        {**EXCHANGE, "payment_method_id": "gift_card_0000000"},
    )

    assert error_code(text) == ToolErrorCode.PAYMENT_METHOD_UNVERIFIED
    assert harness.context.confirmation.pending is None


@pytest.mark.asyncio
async def test_invalid_arguments_are_rejected_without_echoing_input_or_using_budget() -> None:
    harness = Harness(FakeEnv())

    text, activation = await harness.call(
        AgentName.CUSTOMER_ORDER,
        "find_user_id_by_email",
        {"email": "a@b.co", "user_id": "secret-SENTINEL"},
    )

    assert error_code(text) == ToolErrorCode.INVALID_ARGUMENTS
    assert "SENTINEL" not in text
    assert activation.records[-1].rejected_fields == ("user_id",)
    assert activation.calls_used == 0
    bad_order, _ = await harness.call(
        AgentName.ORDER_FULFILLMENT, "cancel_pending_order", {"order_id": "W1", "reason": "x"}
    )
    assert error_code(bad_order) == ToolErrorCode.INVALID_ARGUMENTS


@pytest.mark.asyncio
async def test_each_activation_is_capped_at_its_tool_budget() -> None:
    harness = Harness(FakeEnv())
    activation = Activation(agent=AgentName.CATALOG_PRICING, budget=4)

    for _ in range(5):
        text, _ = await harness.call(
            AgentName.CATALOG_PRICING, "calculate", {"expression": "1+1"}, activation=activation
        )

    assert error_code(text) == ToolErrorCode.BUDGET_EXHAUSTED
    assert len(harness.env.calls) == 4


@pytest.mark.asyncio
async def test_transfer_ends_all_further_tool_use() -> None:
    harness = Harness(FakeEnv(transfer_to_human_agents=("Transfer successful", False)))

    await harness.call(
        AgentName.POLICY_ESCALATION, "transfer_to_human_agents", {"summary": "Needs a human."}
    )
    text, _ = await harness.call(AgentName.CATALOG_PRICING, "list_all_product_types", {})

    assert harness.context.escalated is True
    assert error_code(text) == ToolErrorCode.PERMISSION_DENIED


@pytest.mark.asyncio
async def test_environment_errors_are_passed_through_as_failed() -> None:
    harness = Harness(FakeEnv(find_user_id_by_email=("Error: User not found", True)))

    text, activation = await harness.call(
        AgentName.CUSTOMER_ORDER, "find_user_id_by_email", {"email": "nobody@example.com"}
    )

    assert text == "Error: User not found"
    assert last_disposition(activation) is ToolDisposition.FAILED
    assert harness.context.verified_user_id is None


@pytest.mark.asyncio
async def test_mutations_are_staged_until_confirmed_and_approvals_are_single_use() -> None:
    harness = Harness(FakeEnv(exchange_delivered_order_items=(order_json(), False)))
    await harness.verify()
    await harness.inspect()
    gate = harness.context.confirmation

    staged, activation = await harness.call(
        AgentName.ORDER_FULFILLMENT, "exchange_delivered_order_items", EXCHANGE, confirmed=True
    )
    assert error_code(staged) == ToolErrorCode.CONFIRMATION_REQUIRED
    assert last_disposition(activation) is ToolDisposition.STAGED
    assert gate.awaiting_presentation

    gate.present()
    gate.observe_user_turn("Yes, please go ahead.")
    blocked, activation = await harness.call(
        AgentName.ORDER_FULFILLMENT, "exchange_delivered_order_items", EXCHANGE, confirmed=False
    )
    assert error_code(blocked) == ToolErrorCode.CONFIRMATION_REQUIRED
    assert last_disposition(activation) is ToolDisposition.DENIED
    assert harness.context.user_confirmed_mutation

    executed, activation = await harness.call(
        AgentName.ORDER_FULFILLMENT, "exchange_delivered_order_items", EXCHANGE, confirmed=True
    )
    assert last_disposition(activation) is ToolDisposition.EXECUTED
    assert json.loads(executed)["order_id"] == ORDER

    replay, activation = await harness.call(
        AgentName.ORDER_FULFILLMENT, "exchange_delivered_order_items", EXCHANGE, confirmed=True
    )
    assert last_disposition(activation) is ToolDisposition.STAGED
    assert [name for name, _ in harness.env.calls].count("exchange_delivered_order_items") == 1
    assert error_code(replay) == ToolErrorCode.CONFIRMATION_REQUIRED
