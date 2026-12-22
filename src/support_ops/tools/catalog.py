"""The governed tool catalog: 17 ``ToolSpec``s with strict per-agent allowlists (4-4-7-2)."""

from collections.abc import Mapping
from types import MappingProxyType

from support_ops.tools.contracts import ARGS_MODELS
from support_ops.tools.registry import ToolRegistry
from support_ops.tools.spec import AgentName, SideEffect, ToolExecution, ToolName, ToolSpec

AGENT_TOOLS: Mapping[AgentName, tuple[ToolName, ...]] = MappingProxyType(
    {
        AgentName.SUPERVISOR: (),
        AgentName.CUSTOMER_ORDER: (
            ToolName.FIND_USER_ID_BY_EMAIL,
            ToolName.FIND_USER_ID_BY_NAME_ZIP,
            ToolName.GET_USER_DETAILS,
            ToolName.GET_ORDER_DETAILS,
        ),
        AgentName.CATALOG_PRICING: (
            ToolName.LIST_ALL_PRODUCT_TYPES,
            ToolName.GET_PRODUCT_DETAILS,
            ToolName.GET_ITEM_DETAILS,
            ToolName.CALCULATE,
        ),
        AgentName.ORDER_FULFILLMENT: (
            ToolName.CANCEL_PENDING_ORDER,
            ToolName.MODIFY_PENDING_ORDER_ITEMS,
            ToolName.MODIFY_PENDING_ORDER_ADDRESS,
            ToolName.MODIFY_PENDING_ORDER_PAYMENT,
            ToolName.EXCHANGE_DELIVERED_ORDER_ITEMS,
            ToolName.RETURN_DELIVERED_ORDER_ITEMS,
            ToolName.MODIFY_USER_ADDRESS,
        ),
        AgentName.POLICY_ESCALATION: (
            ToolName.SEARCH_POLICY,
            ToolName.TRANSFER_TO_HUMAN_AGENTS,
        ),
    }
)

# Usable before identity verification (architecture §4, check 5).
PRE_VERIFICATION_TOOLS = frozenset(
    {
        ToolName.FIND_USER_ID_BY_EMAIL,
        ToolName.FIND_USER_ID_BY_NAME_ZIP,
        ToolName.LIST_ALL_PRODUCT_TYPES,
        ToolName.GET_PRODUCT_DETAILS,
        ToolName.GET_ITEM_DETAILS,
        ToolName.CALCULATE,
        ToolName.SEARCH_POLICY,
        ToolName.TRANSFER_TO_HUMAN_AGENTS,
    }
)

# Fallback descriptions; τ²'s own tool descriptions are preferred when available.
DESCRIPTIONS: Mapping[ToolName, str] = MappingProxyType(
    {
        ToolName.FIND_USER_ID_BY_EMAIL: "Find a user ID by email address.",
        ToolName.FIND_USER_ID_BY_NAME_ZIP: "Find a user ID by first name, last name and zip.",
        ToolName.GET_USER_DETAILS: "Get a user's profile, payment methods and order IDs.",
        ToolName.GET_ORDER_DETAILS: "Get an order's status, items, address and payments.",
        ToolName.LIST_ALL_PRODUCT_TYPES: "List product names and their product IDs.",
        ToolName.GET_PRODUCT_DETAILS: "Get a product's variants (item IDs, options, price).",
        ToolName.GET_ITEM_DETAILS: "Get one item variant's options, price and availability.",
        ToolName.CALCULATE: "Evaluate an arithmetic expression (+ - * / and parentheses).",
        ToolName.CANCEL_PENDING_ORDER: "Cancel a pending order.",
        ToolName.MODIFY_PENDING_ORDER_ITEMS: "Swap items of a pending order (same product).",
        ToolName.MODIFY_PENDING_ORDER_ADDRESS: "Change the shipping address of a pending order.",
        ToolName.MODIFY_PENDING_ORDER_PAYMENT: "Change the payment method of a pending order.",
        ToolName.EXCHANGE_DELIVERED_ORDER_ITEMS: "Exchange items of a delivered order.",
        ToolName.RETURN_DELIVERED_ORDER_ITEMS: "Return items of a delivered order.",
        ToolName.MODIFY_USER_ADDRESS: "Change a user's default address.",
        ToolName.SEARCH_POLICY: (
            "Search the retail policy. Returns the most relevant policy sections verbatim, "
            "each with its section path, for citation."
        ),
        ToolName.TRANSFER_TO_HUMAN_AGENTS: (
            "Transfer the customer to a human agent, with a summary of the issue."
        ),
    }
)

_MUTATIONS = frozenset(AGENT_TOOLS[AgentName.ORDER_FULFILLMENT])


def _side_effect(name: ToolName) -> SideEffect:
    if name in _MUTATIONS:
        return SideEffect.MUTATE
    if name is ToolName.TRANSFER_TO_HUMAN_AGENTS:
        return SideEffect.ESCALATE
    return SideEffect.READ


def build_tool_specs() -> dict[ToolName, ToolSpec]:
    owners: dict[ToolName, set[AgentName]] = {name: set() for name in ToolName}
    for agent, names in AGENT_TOOLS.items():
        for name in names:
            owners[name].add(agent)
    return {
        name: ToolSpec(
            name=name,
            description=DESCRIPTIONS[name],
            side_effect=_side_effect(name),
            execution=(
                ToolExecution.LOCAL if name is ToolName.SEARCH_POLICY else ToolExecution.ENVIRONMENT
            ),
            args_model=ARGS_MODELS[name],
            allowed_agents=frozenset(owners[name]),
            requires_identity=name not in PRE_VERIFICATION_TOOLS,
        )
        for name in ToolName
    }


def build_tool_registry() -> ToolRegistry:
    return ToolRegistry(build_tool_specs())
