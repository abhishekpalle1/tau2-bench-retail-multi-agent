"""Agent output contracts."""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints


class NextStep(StrEnum):
    CUSTOMER_ORDER = "customer_order"
    CATALOG_PRICING = "catalog_pricing"
    ORDER_FULFILLMENT = "order_fulfillment"
    POLICY_ESCALATION = "policy_escalation"
    RESPOND_TO_USER = "respond_to_user"


class SupervisorDecision(BaseModel):
    """The Supervisor's structured output for one step.

    ``task_brief`` is for the chosen specialist; ``message_to_user`` is used only with
    ``respond_to_user``. ``user_confirmed_action`` can only block a mutation (it is ANDed
    with the deterministic confirmation gate), never approve one on its own.
    """

    model_config = ConfigDict(extra="forbid")

    next_step: NextStep
    task_brief: Annotated[str, StringConstraints(max_length=4000)]
    message_to_user: Annotated[str, StringConstraints(max_length=4000)]
    user_confirmed_action: bool
