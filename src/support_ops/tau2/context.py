"""Per-episode context: τ² tool schemas, the domain policy and deterministic episode state.

The agent never holds a private ``RetailDB``: τ²'s environment executes and scores every
retail tool call. This context only records what code has observed in tool results, so the
deterministic guards can reason about identity, ownership and confirmation.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from support_ops.tau2.confirmation import ConfirmationGate


@dataclass(frozen=True, slots=True)
class OrderSnapshot:
    order_id: str
    user_id: str
    status: str
    item_ids: tuple[str, ...]
    payment_method_ids: frozenset[str]


@dataclass(slots=True)
class EpisodeState:
    verified_user_id: str | None = None
    # The verified user's order IDs, once get_user_details has been observed.
    known_order_ids: frozenset[str] | None = None
    known_payment_method_ids: frozenset[str] = frozenset()
    # Only orders observed to belong to the verified user are recorded.
    orders: dict[str, OrderSnapshot] = field(default_factory=dict)
    escalated: bool = False

    @property
    def inspected_order_ids(self) -> frozenset[str]:
        return frozenset(self.orders)

    def owned_order(self, order_id: str) -> OrderSnapshot | None:
        snapshot = self.orders.get(order_id)
        if snapshot is None or snapshot.user_id != self.verified_user_id:
            return None
        return snapshot

    def payment_method_known(self, payment_method_id: str) -> bool:
        if payment_method_id in self.known_payment_method_ids:
            return True
        return any(
            payment_method_id in snapshot.payment_method_ids
            for snapshot in self.orders.values()
            if snapshot.user_id == self.verified_user_id
        )


@dataclass(frozen=True, slots=True)
class ToolSchema:
    name: str
    description: str
    parameters: frozenset[str]


class Tau2RetailContext:
    """One τ² episode: tool schemas from τ², the policy text and episode state."""

    def __init__(self, *, policy: str, tool_schemas: Mapping[str, ToolSchema] | None = None):
        self.policy = policy
        self.tool_schemas: Mapping[str, ToolSchema] = dict(tool_schemas or {})
        self.state = EpisodeState()
        self.confirmation = ConfirmationGate()

    @classmethod
    def from_tau2_tools(cls, tools: Iterable[Any], policy: str) -> "Tau2RetailContext":
        schemas: dict[str, ToolSchema] = {}
        for tool in tools:
            function = tool.openai_schema["function"]
            properties = function.get("parameters", {}).get("properties", {})
            schemas[str(function["name"])] = ToolSchema(
                name=str(function["name"]),
                description=str(function.get("description") or ""),
                parameters=frozenset(str(key) for key in properties),
            )
        return cls(policy=policy, tool_schemas=schemas)

    def description_for(self, tool_name: str) -> str | None:
        schema = self.tool_schemas.get(tool_name)
        return schema.description if schema is not None and schema.description else None

    @property
    def verified_user_id(self) -> str | None:
        return self.state.verified_user_id

    @property
    def inspected_order_ids(self) -> frozenset[str]:
        return self.state.inspected_order_ids

    @property
    def user_confirmed_mutation(self) -> bool:
        """The staged mutation was presented and the following user turn affirmed it."""
        return self.confirmation.approved

    @property
    def escalated(self) -> bool:
        return self.state.escalated
