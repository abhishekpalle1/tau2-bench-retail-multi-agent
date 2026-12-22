"""Per-agent tool allowlists (architecture §3.1): 4-4-7-2, Supervisor has no tools."""

import pytest

from support_ops.tau2.context import Tau2RetailContext
from support_ops.tools.catalog import AGENT_TOOLS, build_tool_registry
from support_ops.tools.errors import ToolErrorCode
from support_ops.tools.registry import Activation, Refusal
from support_ops.tools.spec import AgentName, SideEffect, ToolDisposition, ToolName


def test_every_tool_has_exactly_one_owner_and_the_split_is_4_4_7_2() -> None:
    registry = build_tool_registry()
    owned = [name for names in AGENT_TOOLS.values() for name in names]

    assert sorted(owned) == sorted(ToolName)
    assert [len(registry.tools_for(agent)) for agent in AgentName] == [0, 4, 4, 7, 2]


def test_only_order_fulfillment_holds_mutating_tools() -> None:
    registry = build_tool_registry()

    for agent in AgentName:
        mutating = [s for s in registry.tools_for(agent) if s.side_effect is SideEffect.MUTATE]
        assert bool(mutating) is (agent is AgentName.ORDER_FULFILLMENT), agent
    escalate = registry.spec("transfer_to_human_agents")
    assert escalate is not None
    assert escalate.side_effect is SideEffect.ESCALATE


@pytest.mark.parametrize(
    ("agent", "tool"),
    [
        (AgentName.CUSTOMER_ORDER, "cancel_pending_order"),
        (AgentName.CATALOG_PRICING, "get_order_details"),
        (AgentName.POLICY_ESCALATION, "modify_user_address"),
        (AgentName.ORDER_FULFILLMENT, "get_user_details"),
        (AgentName.SUPERVISOR, "search_policy"),
        (AgentName.CUSTOMER_ORDER, "not_a_tool"),
    ],
)
def test_calls_outside_the_allowlist_are_denied_before_validation(
    agent: AgentName, tool: str
) -> None:
    activation = Activation(agent=agent, budget=4)

    outcome = build_tool_registry().admit(
        activation, Tau2RetailContext(policy=""), tool, "not even json"
    )

    assert isinstance(outcome, Refusal)
    assert outcome.error.code is ToolErrorCode.PERMISSION_DENIED
    assert outcome.disposition is ToolDisposition.DENIED
    assert activation.calls_used == 0
