"""Agent topology: specialist roles, their governed tools, budgets and instructions."""

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from support_ops.agents.contracts import NextStep
from support_ops.agents.instructions import SPECIALIST_INSTRUCTIONS, SPECIALIST_TITLES
from support_ops.tau2.context import Tau2RetailContext
from support_ops.tools.registry import ToolRegistry
from support_ops.tools.spec import AgentName, ToolSpec

SPECIALIST_TOOL_BUDGET = 4
SUPERVISOR_STEP_BUDGET = 6

NEXT_STEP_AGENTS: Mapping[NextStep, AgentName] = MappingProxyType(
    {
        NextStep.CUSTOMER_ORDER: AgentName.CUSTOMER_ORDER,
        NextStep.CATALOG_PRICING: AgentName.CATALOG_PRICING,
        NextStep.ORDER_FULFILLMENT: AgentName.ORDER_FULFILLMENT,
        NextStep.POLICY_ESCALATION: AgentName.POLICY_ESCALATION,
    }
)


@dataclass(frozen=True, slots=True)
class SpecialistDefinition:
    agent: AgentName
    title: str
    instructions: str
    tools: tuple[ToolSpec, ...]
    budget: int = SPECIALIST_TOOL_BUDGET


def build_specialists(
    registry: ToolRegistry, context: Tau2RetailContext
) -> dict[AgentName, SpecialistDefinition]:
    """Specialists with their registry allowlists; τ²'s tool descriptions are preferred."""
    specialists: dict[AgentName, SpecialistDefinition] = {}
    for agent in NEXT_STEP_AGENTS.values():
        tools = tuple(
            dataclasses.replace(
                spec, description=context.description_for(spec.name.value) or spec.description
            )
            for spec in registry.tools_for(agent)
        )
        specialists[agent] = SpecialistDefinition(
            agent=agent,
            title=SPECIALIST_TITLES[agent],
            instructions=SPECIALIST_INSTRUCTIONS[agent],
            tools=tools,
        )
    return specialists
