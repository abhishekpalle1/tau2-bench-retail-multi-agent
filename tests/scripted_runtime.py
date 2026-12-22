"""A scripted ``AgentRuntime`` for offline tests: no LLM, fully deterministic.

Supervisor decisions and specialist tool plans are consumed in order. Every specialist tool
call goes through the real ``ToolInvoker`` (and therefore the governed ``ToolRegistry``).
"""

import json
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from support_ops.agents.contracts import NextStep, SupervisorDecision
from support_ops.agents.definitions import SpecialistDefinition
from support_ops.agents.runtime import ToolInvoker
from support_ops.tools.spec import AgentName

type ToolPlan = list[tuple[str, Mapping[str, Any]]]


def route(
    step: NextStep, brief: str = "Handle the request.", *, confirmed: bool = False
) -> SupervisorDecision:
    return SupervisorDecision(
        next_step=step, task_brief=brief, message_to_user="", user_confirmed_action=confirmed
    )


def reply(message: str) -> SupervisorDecision:
    return SupervisorDecision(
        next_step=NextStep.RESPOND_TO_USER,
        task_brief="",
        message_to_user=message,
        user_confirmed_action=False,
    )


class ScriptExhaustedError(AssertionError):
    pass


@dataclass
class ScriptedRuntime:
    decisions: deque[SupervisorDecision | Exception] = field(default_factory=deque)
    plans: dict[AgentName, deque[ToolPlan | Exception]] = field(default_factory=dict)
    supervisor_briefs: list[str] = field(default_factory=list)
    specialist_briefs: list[tuple[AgentName, str]] = field(default_factory=list)
    tool_results: list[tuple[str, str]] = field(default_factory=list)

    def script(self, *decisions: SupervisorDecision | Exception) -> "ScriptedRuntime":
        self.decisions.extend(decisions)
        return self

    def plan(self, agent: AgentName, *plans: ToolPlan | Exception) -> "ScriptedRuntime":
        self.plans.setdefault(agent, deque()).extend(plans)
        return self

    def drained(self) -> bool:
        return not self.decisions and not any(self.plans.values())

    async def decide(self, brief: str) -> SupervisorDecision:
        self.supervisor_briefs.append(brief)
        if not self.decisions:
            raise ScriptExhaustedError("No scripted Supervisor decision left.")
        decision = self.decisions.popleft()
        if isinstance(decision, Exception):
            raise decision
        return decision

    async def run_specialist(
        self, definition: SpecialistDefinition, task_brief: str, invoker: ToolInvoker
    ) -> str:
        self.specialist_briefs.append((definition.agent, task_brief))
        queue = self.plans.get(definition.agent)
        if not queue:
            raise ScriptExhaustedError(f"No scripted plan left for {definition.agent.value}.")
        plan = queue.popleft()
        if isinstance(plan, Exception):
            raise plan
        lines: list[str] = []
        for tool_name, arguments in plan:
            result = await invoker(tool_name, json.dumps(dict(arguments)))
            self.tool_results.append((tool_name, result))
            lines.append(f"{tool_name} -> {result}")
        return "\n".join(lines) or "No tool calls were needed."


def results_for(runtime: ScriptedRuntime, tool_name: str) -> Iterable[str]:
    return [result for name, result in runtime.tool_results if name == tool_name]
