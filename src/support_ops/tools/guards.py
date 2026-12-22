"""Pure deterministic guards (architecture §4, checks 5-9).

Each guard inspects only validated arguments and code-observed episode state. The first
violation wins; no τ² tool call is made for a refused call.
"""

from collections.abc import Callable, Mapping
from typing import Any

from support_ops.tau2.context import EpisodeState
from support_ops.tools.errors import ToolError, ToolErrorCode
from support_ops.tools.spec import ToolName, ToolSpec

ORDER_MUTATIONS = frozenset(
    {
        ToolName.CANCEL_PENDING_ORDER,
        ToolName.MODIFY_PENDING_ORDER_ITEMS,
        ToolName.MODIFY_PENDING_ORDER_ADDRESS,
        ToolName.MODIFY_PENDING_ORDER_PAYMENT,
        ToolName.EXCHANGE_DELIVERED_ORDER_ITEMS,
        ToolName.RETURN_DELIVERED_ORDER_ITEMS,
    }
)

type Arguments = Mapping[str, Any]
type Guard = Callable[[ToolSpec, Arguments, EpisodeState], ToolError | None]


def require_identity(spec: ToolSpec, args: Arguments, state: EpisodeState) -> ToolError | None:
    if spec.requires_identity and state.verified_user_id is None:
        return ToolError(ToolErrorCode.IDENTITY_NOT_VERIFIED)
    return None


def require_verified_user(spec: ToolSpec, args: Arguments, state: EpisodeState) -> ToolError | None:
    user_id = args.get("user_id")
    if user_id is not None and user_id != state.verified_user_id:
        return ToolError(ToolErrorCode.USER_MISMATCH)
    return None


def require_listed_order(spec: ToolSpec, args: Arguments, state: EpisodeState) -> ToolError | None:
    if spec.name is not ToolName.GET_ORDER_DETAILS or state.known_order_ids is None:
        return None
    if args.get("order_id") not in state.known_order_ids:
        return ToolError(ToolErrorCode.USER_MISMATCH, "The order is not in the customer's list.")
    return None


def require_inspected_order(
    spec: ToolSpec, args: Arguments, state: EpisodeState
) -> ToolError | None:
    if spec.name in ORDER_MUTATIONS and state.owned_order(str(args.get("order_id"))) is None:
        return ToolError(ToolErrorCode.ORDER_NOT_INSPECTED)
    return None


def require_known_payment_method(
    spec: ToolSpec, args: Arguments, state: EpisodeState
) -> ToolError | None:
    payment_method_id = args.get("payment_method_id")
    if payment_method_id is not None and not state.payment_method_known(str(payment_method_id)):
        return ToolError(ToolErrorCode.PAYMENT_METHOD_UNVERIFIED)
    return None


GUARDS: tuple[Guard, ...] = (
    require_identity,
    require_verified_user,
    require_listed_order,
    require_inspected_order,
    require_known_payment_method,
)


def first_violation(spec: ToolSpec, args: Arguments, state: EpisodeState) -> ToolError | None:
    for guard in GUARDS:
        error = guard(spec, args, state)
        if error is not None:
            return error
    return None
