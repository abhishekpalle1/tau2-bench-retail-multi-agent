"""OpenAI Agents SDK implementation of ``AgentRuntime`` (Gemini via ``model_provider``)."""

from agents import Agent, ModelSettings, RunConfig, Runner
from agents.exceptions import MaxTurnsExceeded
from agents.tool import Tool

from support_ops.agents.contracts import SupervisorDecision
from support_ops.agents.definitions import SpecialistDefinition
from support_ops.agents.instructions import supervisor_instructions
from support_ops.agents.model_provider import ChatModel, configure_agents_sdk
from support_ops.agents.runtime import ToolInvoker
from support_ops.agents.tool_adapter import build_function_tool
from support_ops.observability.model_hooks import ModelTelemetry
from support_ops.tools.spec import AgentName

_RUN_CONFIG = RunConfig(tracing_disabled=True, workflow_name="support_ops_tau2")
# One structured-output request, plus one retry turn the SDK may need.
_SUPERVISOR_MAX_TURNS = 2
BUDGET_EXHAUSTED_REPORT = "Stopped before a final report: the tool-call budget was exhausted."


class SdkAgentRuntime:
    def __init__(self, *, model: ChatModel, policy: str) -> None:
        configure_agents_sdk()
        self._model = model
        self._telemetry = ModelTelemetry(model_name=str(model.model))
        self._supervisor: Agent[None] = Agent(
            name=AgentName.SUPERVISOR.value,
            instructions=supervisor_instructions(policy),
            model=model,
            output_type=SupervisorDecision,
        )

    async def decide(self, brief: str) -> SupervisorDecision:
        with self._telemetry.observe(AgentName.SUPERVISOR) as hooks:
            result = await Runner.run(
                self._supervisor,
                brief,
                max_turns=_SUPERVISOR_MAX_TURNS,
                hooks=hooks,
                run_config=_RUN_CONFIG,
            )
        return result.final_output_as(SupervisorDecision, raise_if_incorrect_type=True)

    async def run_specialist(
        self, definition: SpecialistDefinition, task_brief: str, invoker: ToolInvoker
    ) -> str:
        tools: list[Tool] = [build_function_tool(spec, invoker) for spec in definition.tools]
        agent: Agent[None] = Agent(
            name=definition.agent.value,
            instructions=definition.instructions,
            model=self._model,
            tools=tools,
            model_settings=ModelSettings(parallel_tool_calls=False),
        )
        try:
            with self._telemetry.observe(definition.agent) as hooks:
                result = await Runner.run(
                    agent,
                    task_brief,
                    # Each tool call costs one model turn, plus the final report.
                    max_turns=definition.budget + 2,
                    hooks=hooks,
                    run_config=_RUN_CONFIG,
                )
        except MaxTurnsExceeded:
            return BUDGET_EXHAUSTED_REPORT
        return str(result.final_output)
