"""Tool vocabulary: names, agents, side effects and the immutable ``ToolSpec``."""

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel

from support_ops.tools.errors import ToolErrorCode


class AgentName(StrEnum):
    SUPERVISOR = "supervisor"
    CUSTOMER_ORDER = "customer_order"
    CATALOG_PRICING = "catalog_pricing"
    ORDER_FULFILLMENT = "order_fulfillment"
    POLICY_ESCALATION = "policy_escalation"


class SideEffect(StrEnum):
    READ = "READ"
    MUTATE = "MUTATE"
    ESCALATE = "ESCALATE"


class ToolExecution(StrEnum):
    """Where an admitted call runs: locally, or as a τ² ``ToolCall`` in τ²'s environment."""

    LOCAL = "local"
    ENVIRONMENT = "environment"


class ToolName(StrEnum):
    FIND_USER_ID_BY_EMAIL = "find_user_id_by_email"
    FIND_USER_ID_BY_NAME_ZIP = "find_user_id_by_name_zip"
    GET_USER_DETAILS = "get_user_details"
    GET_ORDER_DETAILS = "get_order_details"
    LIST_ALL_PRODUCT_TYPES = "list_all_product_types"
    GET_PRODUCT_DETAILS = "get_product_details"
    GET_ITEM_DETAILS = "get_item_details"
    CALCULATE = "calculate"
    CANCEL_PENDING_ORDER = "cancel_pending_order"
    MODIFY_PENDING_ORDER_ITEMS = "modify_pending_order_items"
    MODIFY_PENDING_ORDER_ADDRESS = "modify_pending_order_address"
    MODIFY_PENDING_ORDER_PAYMENT = "modify_pending_order_payment"
    EXCHANGE_DELIVERED_ORDER_ITEMS = "exchange_delivered_order_items"
    RETURN_DELIVERED_ORDER_ITEMS = "return_delivered_order_items"
    MODIFY_USER_ADDRESS = "modify_user_address"
    SEARCH_POLICY = "search_policy"
    TRANSFER_TO_HUMAN_AGENTS = "transfer_to_human_agents"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: ToolName
    description: str
    side_effect: SideEffect
    execution: ToolExecution
    args_model: type[BaseModel]
    allowed_agents: frozenset[AgentName]
    # False only for tools usable before the customer's identity is verified.
    requires_identity: bool

    def allows(self, agent: AgentName) -> bool:
        return agent in self.allowed_agents


class ToolDisposition(StrEnum):
    EXECUTED = "executed"
    DENIED = "denied"
    STAGED = "staged"
    FAILED = "failed"
    # Executed by τ², but the result was withheld from the agent by a post-check.
    WITHHELD = "withheld"


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """Privacy-safe record of one tool call: no arguments, results or identifiers."""

    sequence: int
    agent: AgentName
    tool_name: ToolName | None
    side_effect: SideEffect | None
    execution: ToolExecution | None
    disposition: ToolDisposition
    error_code: ToolErrorCode | None = None
    rejected_fields: tuple[str, ...] = ()
