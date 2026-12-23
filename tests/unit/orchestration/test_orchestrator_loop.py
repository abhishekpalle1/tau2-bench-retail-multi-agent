"""The deterministic per-turn loop (architecture §3.2), driven by a scripted runtime."""

import json
from collections.abc import Mapping
from typing import Any

import pytest

from scripted_runtime import ScriptedRuntime, reply, route
from span_capture import attrs, finished, one
from support_ops.agents.contracts import NextStep
from support_ops.agents.orchestrator import FALLBACK_REPLY, TRANSFER_MESSAGE, SupportOrchestrator
from support_ops.observability.attributes import Attr, EventName, SpanName
from support_ops.observability.tracing import capture_spans
from support_ops.tau2.context import Tau2RetailContext
from support_ops.tau2.data import load_retail_policy
from support_ops.tools.spec import AgentName

USER = "emma_smith_8564"
ORDER = "#W2417020"
VERIFY = ("find_user_id_by_name_zip", {"first_name": "Emma", "last_name": "Smith", "zip": "10192"})
INSPECT = ("get_order_details", {"order_id": ORDER})
CANCEL = ("cancel_pending_order", {"order_id": ORDER, "reason": "no longer needed"})
ORDER_JSON = json.dumps(
    {
        "order_id": ORDER,
        "user_id": USER,
        "status": "pending",
        "items": [{"item_id": "1234567890"}],
        "payment_history": [{"payment_method_id": "paypal_3191593"}],
    }
)


class FakeGateway:
    def __init__(self) -> None:
        self.responses: dict[str, tuple[str, bool]] = {
            "find_user_id_by_name_zip": (USER, False),
            "get_order_details": (ORDER_JSON, False),
            "cancel_pending_order": (ORDER_JSON.replace("pending", "cancelled"), False),
            "transfer_to_human_agents": ("Transfer successful", False),
        }
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, tool_name: str, arguments: Mapping[str, Any]) -> tuple[str, bool]:
        self.calls.append((tool_name, dict(arguments)))
        return self.responses.get(tool_name, ("{}", False))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def build(runtime: ScriptedRuntime, *, steps: int = 6) -> tuple[SupportOrchestrator, FakeGateway]:
    gateway = FakeGateway()
    orchestrator = SupportOrchestrator(
        runtime=runtime,
        context=Tau2RetailContext(policy=load_retail_policy()),
        gateway=gateway,
        supervisor_steps=steps,
    )
    return orchestrator, gateway


@pytest.mark.asyncio
async def test_supervisor_reply_ends_the_turn() -> None:
    runtime = ScriptedRuntime().script(reply("Hello! How can I help?"))
    orchestrator, gateway = build(runtime)

    assert await orchestrator.handle_user_turn("hi") == "Hello! How can I help?"
    assert gateway.calls == []
    assert orchestrator.transcript[-2:] == [("user", "hi"), ("assistant", "Hello! How can I help?")]


@pytest.mark.asyncio
async def test_step_budget_ends_in_a_fallback_reply() -> None:
    runtime = ScriptedRuntime().script(
        RuntimeError("model down"),
        reply("   "),
        *[route(NextStep.CATALOG_PRICING) for _ in range(4)],
        reply("never reached"),
    )
    runtime.plan(AgentName.CATALOG_PRICING, *[[] for _ in range(4)])
    orchestrator, _ = build(runtime)

    with capture_spans() as exporter:
        assert await orchestrator.handle_user_turn("help") == FALLBACK_REPLY

    turn = one(exporter, SpanName.TURN)
    assert attrs(turn)[Attr.SUPERVISOR_STEPS] == 6
    assert attrs(turn)[Attr.TURN_OUTCOME] == "fallback"
    assert EventName.FALLBACK_REPLY in [event.name for event in turn.events]
    assert len(runtime.decisions) == 1


@pytest.mark.asyncio
async def test_specialist_failure_is_reported_and_the_loop_continues() -> None:
    runtime = ScriptedRuntime().script(route(NextStep.CUSTOMER_ORDER), reply("Sorry about that."))
    runtime.plan(AgentName.CUSTOMER_ORDER, RuntimeError("boom"))
    orchestrator, _ = build(runtime)

    assert await orchestrator.handle_user_turn("find me") == "Sorry about that."
    assert "The specialist failed before reporting." in runtime.supervisor_briefs[-1]


@pytest.mark.asyncio
async def test_policy_search_runs_locally_not_in_the_environment() -> None:
    runtime = ScriptedRuntime().script(route(NextStep.POLICY_ESCALATION), reply("Per policy..."))
    runtime.plan(AgentName.POLICY_ESCALATION, [("search_policy", {"query": "cancel order"})])
    orchestrator, gateway = build(runtime)

    await orchestrator.handle_user_turn("can I cancel?")

    assert gateway.calls == []
    result = json.loads(runtime.tool_results[0][1])
    assert result["results"][0]["section"].endswith("Cancel pending order")


@pytest.mark.asyncio
async def test_escalation_returns_the_transfer_message_and_ends_the_episode() -> None:
    runtime = ScriptedRuntime().script(route(NextStep.POLICY_ESCALATION))
    runtime.plan(
        AgentName.POLICY_ESCALATION, [("transfer_to_human_agents", {"summary": "Wants a human."})]
    )
    orchestrator, gateway = build(runtime)

    assert await orchestrator.handle_user_turn("human please") == TRANSFER_MESSAGE
    assert await orchestrator.handle_user_turn("hello?") == TRANSFER_MESSAGE
    assert gateway.names() == ["transfer_to_human_agents"]
    assert runtime.drained()


@pytest.mark.asyncio
async def test_mutation_needs_code_rendered_confirmation_then_a_yes_turn() -> None:
    runtime = ScriptedRuntime().script(
        route(NextStep.CUSTOMER_ORDER),
        route(NextStep.ORDER_FULFILLMENT, confirmed=True),
        route(NextStep.ORDER_FULFILLMENT, confirmed=True),
        reply("Your order has been cancelled."),
    )
    runtime.plan(AgentName.CUSTOMER_ORDER, [VERIFY, INSPECT])
    runtime.plan(AgentName.ORDER_FULFILLMENT, [CANCEL], [CANCEL])
    orchestrator, gateway = build(runtime)

    with capture_spans() as exporter:
        prompt = await orchestrator.handle_user_turn("Emma Smith 10192, cancel #W2417020")
        assert "cancel pending order #W2417020 (reason: no longer needed)" in prompt
        assert gateway.names() == ["find_user_id_by_name_zip", "get_order_details"]
        assert orchestrator.context.confirmation.pending is not None

        final = await orchestrator.handle_user_turn("yes")

    assert final == "Your order has been cancelled."
    assert gateway.names()[-1] == "cancel_pending_order"
    assert gateway.names().count("cancel_pending_order") == 1
    fulfillment_brief = runtime.specialist_briefs[-1]
    assert fulfillment_brief[0] is AgentName.ORDER_FULFILLMENT
    assert "# Confirmed action (execute exactly this)" in fulfillment_brief[1]
    assert orchestrator.context.confirmation.pending is None
    assert runtime.drained()
    staged = [span for span in finished(exporter) if span.name == SpanName.TURN and span.events]
    assert [event.name for event in staged[0].events] == [EventName.MUTATION_STAGED]
    first_turn = attrs(staged[0])
    assert first_turn[Attr.INPUT_VALUE] == "Emma Smith 10192, cancel #W2417020"
    assert first_turn[Attr.INPUT_MIME_TYPE] == "text/plain"
    assert first_turn[Attr.OUTPUT_VALUE] == prompt
    assert first_turn[Attr.OUTPUT_MIME_TYPE] == "text/plain"
    verify = attrs(one(exporter, "tool.find_user_id_by_name_zip"))
    assert json.loads(verify[Attr.INPUT_VALUE]) == VERIFY[1]
    assert verify[Attr.INPUT_MIME_TYPE] == "application/json"
    assert verify[Attr.OUTPUT_VALUE] == USER
    assert verify[Attr.OUTPUT_MIME_TYPE] == "text/plain"
    cancels = [attrs(s) for s in finished(exporter) if s.name == "tool.cancel_pending_order"]
    assert "confirmation_required" in cancels[0][Attr.OUTPUT_VALUE]
    assert json.loads(cancels[-1][Attr.OUTPUT_VALUE])["status"] == "cancelled"
    supervisor = [attrs(s) for s in finished(exporter) if s.name == "agent.supervisor"]
    assert "Emma Smith 10192" in supervisor[0][Attr.INPUT_VALUE]
    assert json.loads(supervisor[0][Attr.OUTPUT_VALUE])["next_step"] == "customer_order"


@pytest.mark.asyncio
async def test_unconfirmed_supervisor_flag_blocks_an_approved_mutation() -> None:
    runtime = ScriptedRuntime().script(
        route(NextStep.CUSTOMER_ORDER),
        route(NextStep.ORDER_FULFILLMENT),
        route(NextStep.ORDER_FULFILLMENT, confirmed=False),
        reply("Just to double check, do you want to cancel?"),
    )
    runtime.plan(AgentName.CUSTOMER_ORDER, [VERIFY, INSPECT])
    runtime.plan(AgentName.ORDER_FULFILLMENT, [CANCEL], [CANCEL])
    orchestrator, gateway = build(runtime)

    with capture_spans() as exporter:
        await orchestrator.handle_user_turn("cancel my order please")
        await orchestrator.handle_user_turn("yes")

    assert "cancel_pending_order" not in gateway.names()
    assert "confirmation_required" in runtime.tool_results[-1][1]
    blocked = [s for s in finished(exporter) if s.name == "tool.cancel_pending_order"][-1]
    assert attrs(blocked)[Attr.TOOL_DISPOSITION] == "denied"
    assert json.loads(attrs(blocked)[Attr.INPUT_VALUE]) == CANCEL[1]
    assert attrs(blocked)[Attr.OUTPUT_VALUE] == runtime.tool_results[-1][1]
    assert attrs(blocked)[Attr.OUTPUT_MIME_TYPE] == "application/json"
