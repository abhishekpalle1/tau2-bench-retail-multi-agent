"""``ToolRegistry``: the single governed path for every tool call from every agent.

``admit`` runs, in order: allowlist → escalation lock → strict Pydantic validation →
activation budget → deterministic guards → confirmation gate. ``complete`` captures
code-observed episode state from τ²'s result and withholds results that fail ownership
post-checks. ``invoke`` wraps both around an executor inside a ``tool.*`` span whose
OpenInference input/output carry the raw arguments and the text returned to the agent.
"""

import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from support_ops.observability.attributes import SpanKindLabel, tool_span_name
from support_ops.observability.records import tool_call_attributes
from support_ops.observability.tracing import input_payload, output_payload, record, span
from support_ops.tau2.confirmation import GateDecision, PendingMutation
from support_ops.tau2.context import OrderSnapshot, Tau2RetailContext
from support_ops.tools.errors import ToolError, ToolErrorCode
from support_ops.tools.guards import ORDER_MUTATIONS, first_violation
from support_ops.tools.spec import (
    AgentName,
    SideEffect,
    ToolCallRecord,
    ToolDisposition,
    ToolName,
    ToolSpec,
)

_ESCALATED_DETAIL = "The conversation has been transferred to a human agent."
_SUPERVISOR_UNCONFIRMED = "The Supervisor has not marked this action as confirmed by the user."
_MAX_ERROR_DETAILS = 5


@dataclass(slots=True)
class Activation:
    """One specialist activation: its agent, tool budget and the Supervisor's flag."""

    agent: AgentName
    budget: int
    supervisor_confirmed: bool = False
    calls_used: int = 0
    records: list[ToolCallRecord] = field(default_factory=list)

    @property
    def budget_exhausted(self) -> bool:
        return self.calls_used >= self.budget


@dataclass(frozen=True, slots=True)
class Admission:
    spec: ToolSpec
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Refusal:
    error: ToolError
    disposition: ToolDisposition
    spec: ToolSpec | None = None


# Runs an admitted call; returns (content, error) exactly as τ² reports it.
type ToolExecutor = Callable[[Admission], Awaitable[tuple[str, bool]]]


def _parse_json(content: str) -> Any:
    try:
        return json.loads(content)
    except ValueError:
        return None


def _parse_user_id(content: str) -> str:
    parsed = _parse_json(content)
    return parsed if isinstance(parsed, str) else content.strip()


def _order_snapshot(data: Any) -> OrderSnapshot | None:
    if not isinstance(data, dict):
        return None
    order_id, user_id = data.get("order_id"), data.get("user_id")
    if not isinstance(order_id, str) or not isinstance(user_id, str):
        return None
    items = data.get("items") or []
    payments = data.get("payment_history") or []
    return OrderSnapshot(
        order_id=order_id,
        user_id=user_id,
        status=str(data.get("status", "")),
        item_ids=tuple(
            str(item["item_id"]) for item in items if isinstance(item, dict) and "item_id" in item
        ),
        payment_method_ids=frozenset(
            str(payment["payment_method_id"])
            for payment in payments
            if isinstance(payment, dict) and "payment_method_id" in payment
        ),
    )


def _validation_error(exc: ValidationError) -> ToolError:
    fields: list[str] = []
    details: list[str] = []
    for error in exc.errors(include_url=False, include_input=False):
        location = ".".join(str(part) for part in error["loc"]) or "arguments"
        if error["loc"]:
            fields.append(str(error["loc"][0]))
        if len(details) < _MAX_ERROR_DETAILS:
            details.append(f"{location}: {error['msg']}")
    return ToolError(
        ToolErrorCode.INVALID_ARGUMENTS,
        "; ".join(details),
        rejected_fields=tuple(dict.fromkeys(fields)),
    )


class ToolRegistry:
    def __init__(self, specs: Mapping[ToolName, ToolSpec]) -> None:
        self._specs = dict(specs)

    @property
    def specs(self) -> Mapping[ToolName, ToolSpec]:
        return dict(self._specs)

    def spec(self, name: str) -> ToolSpec | None:
        try:
            return self._specs.get(ToolName(name))
        except ValueError:
            return None

    def tools_for(self, agent: AgentName) -> tuple[ToolSpec, ...]:
        return tuple(spec for spec in self._specs.values() if spec.allows(agent))

    def admit(
        self,
        activation: Activation,
        context: Tau2RetailContext,
        tool_name: str,
        raw_arguments: str | Mapping[str, Any],
    ) -> Admission | Refusal:
        spec = self.spec(tool_name)
        if spec is None or not spec.allows(activation.agent):
            return Refusal(ToolError(ToolErrorCode.PERMISSION_DENIED), ToolDisposition.DENIED)
        if context.state.escalated:
            return Refusal(
                ToolError(ToolErrorCode.PERMISSION_DENIED, _ESCALATED_DETAIL),
                ToolDisposition.DENIED,
                spec,
            )
        try:
            if isinstance(raw_arguments, str):
                model = spec.args_model.model_validate_json(raw_arguments.strip() or "{}")
            else:
                model = spec.args_model.model_validate(dict(raw_arguments), strict=True)
        except ValidationError as exc:
            return Refusal(_validation_error(exc), ToolDisposition.DENIED, spec)
        arguments = model.model_dump(mode="json")
        if activation.budget_exhausted:
            return Refusal(ToolError(ToolErrorCode.BUDGET_EXHAUSTED), ToolDisposition.DENIED, spec)
        activation.calls_used += 1
        violation = first_violation(spec, arguments, context.state)
        if violation is not None:
            return Refusal(violation, ToolDisposition.DENIED, spec)
        if spec.side_effect is SideEffect.MUTATE:
            decision = context.confirmation.check(
                PendingMutation(spec.name, arguments),
                supervisor_confirmed=activation.supervisor_confirmed,
            )
            if decision is GateDecision.STAGED:
                return Refusal(
                    ToolError(ToolErrorCode.CONFIRMATION_REQUIRED), ToolDisposition.STAGED, spec
                )
            if decision is GateDecision.BLOCKED:
                return Refusal(
                    ToolError(ToolErrorCode.CONFIRMATION_REQUIRED, _SUPERVISOR_UNCONFIRMED),
                    ToolDisposition.DENIED,
                    spec,
                )
        return Admission(spec=spec, arguments=arguments)

    def complete(
        self,
        context: Tau2RetailContext,
        admission: Admission,
        content: str,
        error: bool,
    ) -> tuple[str, ToolDisposition, ToolErrorCode | None]:
        """Capture episode state from τ²'s result; return what the agent may see."""
        if error:
            return content, ToolDisposition.FAILED, ToolErrorCode.TOOL_FAILED
        state = context.state
        name = admission.spec.name
        if name in (ToolName.FIND_USER_ID_BY_EMAIL, ToolName.FIND_USER_ID_BY_NAME_ZIP):
            user_id = _parse_user_id(content)
            if state.verified_user_id is None:
                state.verified_user_id = user_id
            elif user_id != state.verified_user_id:
                return self._withheld(ToolErrorCode.IDENTITY_LOCKED)
        elif name is ToolName.GET_USER_DETAILS:
            data = _parse_json(content)
            if not isinstance(data, dict) or data.get("user_id") != state.verified_user_id:
                return self._withheld(ToolErrorCode.USER_MISMATCH)
            orders = data.get("orders") or []
            methods = data.get("payment_methods") or {}
            state.known_order_ids = frozenset(str(order) for order in orders)
            state.known_payment_method_ids = frozenset(str(key) for key in methods)
        elif name is ToolName.GET_ORDER_DETAILS or name in ORDER_MUTATIONS:
            snapshot = _order_snapshot(_parse_json(content))
            if snapshot is None or snapshot.user_id != state.verified_user_id:
                return self._withheld(ToolErrorCode.USER_MISMATCH)
            state.orders[snapshot.order_id] = snapshot
        elif name is ToolName.TRANSFER_TO_HUMAN_AGENTS:
            state.escalated = True
        return content, ToolDisposition.EXECUTED, None

    @staticmethod
    def _withheld(code: ToolErrorCode) -> tuple[str, ToolDisposition, ToolErrorCode]:
        return ToolError(code).to_payload(), ToolDisposition.WITHHELD, code

    async def invoke(
        self,
        activation: Activation,
        context: Tau2RetailContext,
        tool_name: str,
        raw_arguments: str | Mapping[str, Any],
        executor: ToolExecutor,
    ) -> str:
        """Admit → execute → complete. Always returns text for the calling agent."""
        known = self.spec(tool_name)
        with span(
            tool_span_name(known.name.value if known is not None else None), SpanKindLabel.TOOL
        ) as current:
            record(current, lambda: input_payload(raw_arguments))
            outcome = self.admit(activation, context, tool_name, raw_arguments)
            if isinstance(outcome, Refusal):
                refused = self._record(
                    activation,
                    outcome.spec,
                    outcome.disposition,
                    outcome.error.code,
                    outcome.error.rejected_fields,
                )
                payload = outcome.error.to_payload()
                record(current, lambda: tool_call_attributes(refused))
                record(current, lambda: output_payload(payload))
                return payload
            try:
                content, error = await executor(outcome)
            except BaseException:
                failed = self._record(
                    activation, outcome.spec, ToolDisposition.FAILED, ToolErrorCode.TOOL_FAILED
                )
                record(current, lambda: tool_call_attributes(failed))
                raise
            text, disposition, code = self.complete(context, outcome, content, error)
            done = self._record(activation, outcome.spec, disposition, code)
            record(current, lambda: tool_call_attributes(done))
            record(current, lambda: output_payload(text))
            return text

    @staticmethod
    def _record(
        activation: Activation,
        spec: ToolSpec | None,
        disposition: ToolDisposition,
        code: ToolErrorCode | None,
        rejected_fields: tuple[str, ...] = (),
    ) -> ToolCallRecord:
        entry = ToolCallRecord(
            sequence=len(activation.records) + 1,
            agent=activation.agent,
            tool_name=spec.name if spec is not None else None,
            side_effect=spec.side_effect if spec is not None else None,
            execution=spec.execution if spec is not None else None,
            disposition=disposition,
            error_code=code,
            rejected_fields=rejected_fields,
        )
        activation.records.append(entry)
        return entry
