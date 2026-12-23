"""``SupportOrchestrator``: the deterministic per-user-turn loop (architecture §3.2).

Python decides everything that matters: the step and tool budgets, which specialist may run,
when a staged mutation is presented for confirmation, when the turn ends after an
escalation, and the fallback reply. Agents only reason inside those bounds.
"""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from support_ops.agents.contracts import NextStep, SupervisorDecision
from support_ops.agents.definitions import (
    NEXT_STEP_AGENTS,
    SUPERVISOR_STEP_BUDGET,
    SpecialistDefinition,
    build_specialists,
)
from support_ops.agents.runtime import AgentRuntime
from support_ops.observability.attributes import (
    Attr,
    EventName,
    MimeType,
    SpanKindLabel,
    SpanName,
    agent_span_name,
)
from support_ops.observability.redaction import safe_error_type
from support_ops.observability.tracing import (
    add_event,
    input_payload,
    mark_exception,
    output_payload,
    record,
    span,
)
from support_ops.tau2.confirmation import describe
from support_ops.tau2.context import Tau2RetailContext
from support_ops.tau2.policy_index import PolicyIndex, render_results
from support_ops.tools.catalog import build_tool_registry
from support_ops.tools.registry import Activation, Admission, ToolRegistry
from support_ops.tools.spec import AgentName, ToolCallRecord, ToolExecution

_logger = logging.getLogger(__name__)

TRANSFER_MESSAGE: Final = "YOU ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD ON."
FALLBACK_REPLY: Final = (
    "I'm sorry, I wasn't able to complete that step. Could you please restate what you need?"
)


class EnvGateway(Protocol):
    """Executes an admitted retail tool call in τ²'s environment, one call at a time."""

    async def execute(self, tool_name: str, arguments: Mapping[str, Any]) -> tuple[str, bool]:
        """Return τ²'s ``(content, error)`` for the call."""
        ...


@dataclass(frozen=True, slots=True)
class SpecialistReport:
    agent: AgentName
    task_brief: str
    text: str
    records: tuple[ToolCallRecord, ...]


@dataclass(slots=True)
class _TurnStats:
    steps: int = 0
    tool_calls: int = 0
    reports: list[SpecialistReport] = field(default_factory=list)


class SupportOrchestrator:
    def __init__(
        self,
        *,
        runtime: AgentRuntime,
        context: Tau2RetailContext,
        gateway: EnvGateway,
        registry: ToolRegistry | None = None,
        policy_index: PolicyIndex | None = None,
        specialists: Mapping[AgentName, SpecialistDefinition] | None = None,
        supervisor_steps: int = SUPERVISOR_STEP_BUDGET,
    ) -> None:
        self.runtime = runtime
        self.context = context
        self.gateway = gateway
        self.registry = registry or build_tool_registry()
        self.policy_index = policy_index or PolicyIndex.from_markdown(context.policy)
        self.specialists = dict(specialists or build_specialists(self.registry, context))
        self.supervisor_steps = supervisor_steps
        self.transcript: list[tuple[str, str]] = []
        self.turns = 0

    def note_assistant_message(self, text: str) -> None:
        """Record an assistant message not produced by this orchestrator (τ²'s greeting)."""
        self.transcript.append(("assistant", text))

    async def handle_user_turn(self, text: str) -> str:
        self.turns += 1
        stats = _TurnStats()
        with span(SpanName.TURN, SpanKindLabel.CHAIN, {Attr.TURN_INDEX: self.turns}) as root:
            record(root, lambda: input_payload(text, MimeType.TEXT))
            self.transcript.append(("user", text))
            if self.context.escalated:
                reply, outcome = TRANSFER_MESSAGE, "escalated"
            else:
                self.context.confirmation.observe_user_turn(text)
                reply, outcome = await self._run_turn(stats)
                if outcome == "fallback":
                    add_event(root, EventName.FALLBACK_REPLY)
                elif outcome == "confirmation_requested":
                    add_event(root, EventName.MUTATION_STAGED)
            self.transcript.append(("assistant", reply))
            record(root, lambda: output_payload(reply, MimeType.TEXT))
            record(
                root,
                lambda: {
                    Attr.TURN_OUTCOME: outcome,
                    Attr.SUPERVISOR_STEPS: stats.steps,
                    Attr.TURN_TOOL_CALLS: stats.tool_calls,
                    Attr.IDENTITY_VERIFIED: self.context.verified_user_id is not None,
                    Attr.CONFIRMATION_PENDING: self.context.confirmation.pending is not None,
                    Attr.ESCALATED: self.context.escalated,
                },
            )
        return reply

    async def _run_turn(self, stats: _TurnStats) -> tuple[str, str]:
        for step in range(1, self.supervisor_steps + 1):
            stats.steps = step
            decision = await self._decide(stats.reports, step)
            if decision is None:
                continue
            if decision.next_step is NextStep.RESPOND_TO_USER:
                message = decision.message_to_user.strip()
                if message:
                    return message, "replied"
                continue
            report = await self._activate(NEXT_STEP_AGENTS[decision.next_step], decision)
            stats.reports.append(report)
            stats.tool_calls += len(report.records)
            if self.context.escalated:
                return TRANSFER_MESSAGE, "escalated"
            if self.context.confirmation.awaiting_presentation:
                return self.context.confirmation.present(), "confirmation_requested"
        return FALLBACK_REPLY, "fallback"

    async def _decide(
        self, reports: list[SpecialistReport], step: int
    ) -> SupervisorDecision | None:
        brief = self._supervisor_brief(reports, step)
        name = AgentName.SUPERVISOR.value
        with span(agent_span_name(name), SpanKindLabel.AGENT, {Attr.AGENT: name}) as current:
            record(current, lambda: input_payload(brief, MimeType.TEXT))
            try:
                decision = await self.runtime.decide(brief)
            except Exception as exc:
                mark_exception(current, exc)
                _logger.warning("Supervisor step failed: %s", safe_error_type(exc))
                return None
            record(current, lambda: output_payload(decision))
            record(
                current,
                lambda: {
                    Attr.NEXT_STEP: decision.next_step.value,
                    Attr.SUPERVISOR_CONFIRMED: decision.user_confirmed_action,
                },
            )
        return decision

    async def _activate(self, agent: AgentName, decision: SupervisorDecision) -> SpecialistReport:
        definition = self.specialists[agent]
        activation = Activation(
            agent=agent,
            budget=definition.budget,
            supervisor_confirmed=(
                agent is AgentName.ORDER_FULFILLMENT and decision.user_confirmed_action
            ),
        )

        async def invoke(tool_name: str, raw_arguments: str) -> str:
            return await self.registry.invoke(
                activation, self.context, tool_name, raw_arguments, self._execute
            )

        brief = self._specialist_brief(agent, decision.task_brief)
        with span(
            agent_span_name(agent.value), SpanKindLabel.AGENT, {Attr.AGENT: agent.value}
        ) as current:
            record(current, lambda: input_payload(brief, MimeType.TEXT))
            try:
                text = await self.runtime.run_specialist(definition, brief, invoke)
                status = "completed"
            except Exception as exc:
                mark_exception(current, exc)
                _logger.warning("Specialist %s failed: %s", agent.value, safe_error_type(exc))
                text, status = "The specialist failed before reporting.", "failed"
            record(current, lambda: output_payload(text, MimeType.TEXT))
            record(
                current,
                lambda: {Attr.AGENT_STATUS: status, Attr.AGENT_TOOL_CALLS: len(activation.records)},
            )
        return SpecialistReport(agent, decision.task_brief, text, tuple(activation.records))

    async def _execute(self, admission: Admission) -> tuple[str, bool]:
        if admission.spec.execution is ToolExecution.LOCAL:
            with span(SpanName.POLICY_SEARCH, SpanKindLabel.RETRIEVER) as current:
                query = str(admission.arguments["query"])
                record(current, lambda: input_payload(query, MimeType.TEXT))
                results = self.policy_index.search(query)
                rendered = render_results(results)
                record(current, lambda: output_payload(rendered))
                record(current, lambda: {Attr.POLICY_RESULT_COUNT: len(results)})
            return rendered, False
        return await self.gateway.execute(admission.spec.name.value, admission.arguments)

    # --- code-built briefs -------------------------------------------------------------

    def _conversation(self) -> str:
        speakers = {"user": "Customer", "assistant": "Assistant"}
        return "\n".join(f"{speakers[role]}: {text}" for role, text in self.transcript)

    def _state_summary(self) -> str:
        state = self.context.state
        lines: list[str] = []
        if state.verified_user_id is None:
            lines.append("- The customer is not authenticated yet.")
        else:
            lines.append(f"- Authenticated user id: {state.verified_user_id}")
        if state.known_order_ids is not None:
            lines.append(f"- Orders of this user: {', '.join(sorted(state.known_order_ids))}")
        if state.known_payment_method_ids:
            methods = ", ".join(sorted(state.known_payment_method_ids))
            lines.append(f"- Payment methods on file: {methods}")
        for snapshot in state.orders.values():
            lines.append(
                f"- Inspected order {snapshot.order_id}: status {snapshot.status}; item ids "
                f"{', '.join(snapshot.item_ids)}; payment methods used "
                f"{', '.join(sorted(snapshot.payment_method_ids))}"
            )
        gate = self.context.confirmation
        if gate.pending is not None and gate.approved:
            lines.append(
                "- The customer explicitly confirmed this staged action in their latest "
                f"message: {describe(gate.pending)}. To perform it, route to "
                "order_fulfillment with exactly this action and user_confirmed_action=true."
            )
        else:
            lines.append("- No action has been confirmed by the customer.")
        return "\n".join(lines)

    @staticmethod
    def _report_lines(reports: list[SpecialistReport]) -> str:
        if not reports:
            return "(none yet)"
        blocks: list[str] = []
        for position, report in enumerate(reports, start=1):
            calls = "; ".join(
                f"{entry.tool_name.value if entry.tool_name else 'unknown'}: "
                f"{entry.disposition.value}"
                + (f" ({entry.error_code.value})" if entry.error_code else "")
                for entry in report.records
            )
            blocks.append(
                f"{position}. {report.agent.value}\n   task: {report.task_brief}\n"
                f"   tool calls: {calls or 'none'}\n   report: {report.text}"
            )
        return "\n".join(blocks)

    def _supervisor_brief(self, reports: list[SpecialistReport], step: int) -> str:
        return (
            f"# Conversation (oldest first)\n{self._conversation()}\n\n"
            f"# Episode state (maintained by code)\n{self._state_summary()}\n\n"
            f"# Specialist reports this turn\n{self._report_lines(reports)}\n\n"
            f"# Step {step} of {self.supervisor_steps}. Decide the next step."
        )

    def _specialist_brief(self, agent: AgentName, task_brief: str) -> str:
        sections = [
            f"# Task from the Supervisor\n{task_brief}",
            f"# Conversation (oldest first)\n{self._conversation()}",
            f"# Episode state (maintained by code)\n{self._state_summary()}",
        ]
        gate = self.context.confirmation
        if agent is AgentName.ORDER_FULFILLMENT and gate.pending is not None and gate.approved:
            arguments = json.dumps(dict(gate.pending.arguments), ensure_ascii=False)
            sections.append(
                "# Confirmed action (execute exactly this)\n"
                f"Call {gate.pending.tool_name.value} with arguments: {arguments}"
            )
        return "\n\n".join(sections)
