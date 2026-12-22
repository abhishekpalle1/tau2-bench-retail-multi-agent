"""Strict Pydantic argument models for the 17 governed tools (16 retail wire tools + 1 local).

Field names match τ²-bench's ``RetailTools`` signatures exactly, so a validated model dumps
to the native wire arguments. ``extra="forbid"`` and ``strict=True`` reject unknown fields
and type coercion.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from support_ops.tools.spec import ToolName

OrderId = Annotated[str, StringConstraints(pattern=r"^#W\d+$", max_length=32)]
UserId = Annotated[str, StringConstraints(pattern=r"^[a-z]+_[a-z]+_\d+$", max_length=64)]
ItemId = Annotated[str, StringConstraints(pattern=r"^\d+$", max_length=32)]
ProductId = Annotated[str, StringConstraints(pattern=r"^\d+$", max_length=32)]
PaymentMethodId = Annotated[
    str, StringConstraints(pattern=r"^(credit_card|gift_card|paypal)_\d+$", max_length=64)
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
OptionalText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)]
ItemIds = Annotated[list[ItemId], Field(min_length=1, max_length=20)]


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class FindUserIdByEmailArgs(ToolArgs):
    email: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]


class FindUserIdByNameZipArgs(ToolArgs):
    first_name: ShortText
    last_name: ShortText
    zip: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]


class GetUserDetailsArgs(ToolArgs):
    user_id: UserId


class GetOrderDetailsArgs(ToolArgs):
    order_id: OrderId


class ListAllProductTypesArgs(ToolArgs):
    pass


class GetProductDetailsArgs(ToolArgs):
    product_id: ProductId


class GetItemDetailsArgs(ToolArgs):
    item_id: ItemId


class CalculateArgs(ToolArgs):
    expression: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class CancelPendingOrderArgs(ToolArgs):
    order_id: OrderId
    reason: Literal["no longer needed", "ordered by mistake"]


class ModifyPendingOrderItemsArgs(ToolArgs):
    order_id: OrderId
    item_ids: ItemIds
    new_item_ids: ItemIds
    payment_method_id: PaymentMethodId


class AddressArgs(ToolArgs):
    address1: ShortText
    address2: OptionalText
    city: ShortText
    state: ShortText
    country: ShortText
    zip: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]


class ModifyPendingOrderAddressArgs(AddressArgs):
    order_id: OrderId


class ModifyPendingOrderPaymentArgs(ToolArgs):
    order_id: OrderId
    payment_method_id: PaymentMethodId


class ExchangeDeliveredOrderItemsArgs(ToolArgs):
    order_id: OrderId
    item_ids: ItemIds
    new_item_ids: ItemIds
    payment_method_id: PaymentMethodId


class ReturnDeliveredOrderItemsArgs(ToolArgs):
    order_id: OrderId
    item_ids: ItemIds
    payment_method_id: PaymentMethodId


class ModifyUserAddressArgs(AddressArgs):
    user_id: UserId


class SearchPolicyArgs(ToolArgs):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class TransferToHumanAgentsArgs(ToolArgs):
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


ARGS_MODELS: dict[ToolName, type[ToolArgs]] = {
    ToolName.FIND_USER_ID_BY_EMAIL: FindUserIdByEmailArgs,
    ToolName.FIND_USER_ID_BY_NAME_ZIP: FindUserIdByNameZipArgs,
    ToolName.GET_USER_DETAILS: GetUserDetailsArgs,
    ToolName.GET_ORDER_DETAILS: GetOrderDetailsArgs,
    ToolName.LIST_ALL_PRODUCT_TYPES: ListAllProductTypesArgs,
    ToolName.GET_PRODUCT_DETAILS: GetProductDetailsArgs,
    ToolName.GET_ITEM_DETAILS: GetItemDetailsArgs,
    ToolName.CALCULATE: CalculateArgs,
    ToolName.CANCEL_PENDING_ORDER: CancelPendingOrderArgs,
    ToolName.MODIFY_PENDING_ORDER_ITEMS: ModifyPendingOrderItemsArgs,
    ToolName.MODIFY_PENDING_ORDER_ADDRESS: ModifyPendingOrderAddressArgs,
    ToolName.MODIFY_PENDING_ORDER_PAYMENT: ModifyPendingOrderPaymentArgs,
    ToolName.EXCHANGE_DELIVERED_ORDER_ITEMS: ExchangeDeliveredOrderItemsArgs,
    ToolName.RETURN_DELIVERED_ORDER_ITEMS: ReturnDeliveredOrderItemsArgs,
    ToolName.MODIFY_USER_ADDRESS: ModifyUserAddressArgs,
    ToolName.SEARCH_POLICY: SearchPolicyArgs,
    ToolName.TRANSFER_TO_HUMAN_AGENTS: TransferToHumanAgentsArgs,
}
