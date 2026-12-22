"""The runtime boundary between deterministic orchestration and LLM agents.

The orchestrator depends only on this protocol, so tests can drive it with a scripted
runtime and production uses the OpenAI Agents SDK (``sdk_runtime``).
"""

from collections.abc import Awaitable, Callable
from typing import Protocol

from support_ops.agents.contracts import SupervisorDecision
from support_ops.agents.definitions import SpecialistDefinition

# (tool_name, raw JSON arguments) -> text returned to the model. Always goes through the
# ToolRegistry; never raises for refused calls.
type ToolInvoker = Callable[[str, str], Awaitable[str]]


class AgentRuntime(Protocol):
    async def decide(self, brief: str) -> SupervisorDecision:
        """Run the Supervisor on a code-built brief."""
        ...

    async def run_specialist(
        self, definition: SpecialistDefinition, task_brief: str, invoker: ToolInvoker
    ) -> str:
        """Run one specialist activation; return its report text for the Supervisor."""
        ...
