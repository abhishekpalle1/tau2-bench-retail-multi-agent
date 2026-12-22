"""τ² ``HalfDuplexAgent`` adapter: one tool call per message, results resume the turn."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest

pytest.importorskip("tau2", reason="tau2-bench is not installed")

from tau2.data_model.message import (
    AssistantMessage,
    MultiToolMessage,
    ToolMessage,
    UserMessage,
)
from tau2.domains.retail.environment import get_environment
from tau2.registry import registry

from scripted_runtime import ScriptedRuntime, reply, route
from support_ops.agents.contracts import NextStep
from support_ops.agents.runtime import AgentRuntime
from support_ops.tau2.agent_adapter import (
    AGENT_NAME,
    AdapterError,
    SupportOpsAgent,
    create_support_ops_agent,
    register,
)
from support_ops.tau2.context import Tau2RetailContext
from support_ops.tools.spec import AgentName

GREETING = "Hi! How can I help you today?"
VERIFY = ("find_user_id_by_name_zip", {"first_name": "Yusuf", "last_name": "Rossi", "zip": "19122"})


def scripted_agent(runtime: ScriptedRuntime) -> SupportOpsAgent:
    @asynccontextmanager
    async def factory(_: Tau2RetailContext) -> AsyncIterator[AgentRuntime]:
        yield runtime

    env = get_environment()
    return SupportOpsAgent(
        tools=env.get_tools(),
        domain_policy=env.get_policy(),
        runtime_factory=factory,
        response_timeout=30,
    )


def test_each_admitted_call_is_one_tool_call_message_and_results_resume_the_turn() -> None:
    runtime = ScriptedRuntime().script(route(NextStep.CUSTOMER_ORDER), reply("You're verified."))
    runtime.plan(AgentName.CUSTOMER_ORDER, [VERIFY])
    env = get_environment()
    agent = scripted_agent(runtime)
    state = agent.get_init_state([AssistantMessage(role="assistant", content=GREETING)])
    try:
        first, state = agent.generate_next_message(
            UserMessage(role="user", content="I'm Yusuf Rossi, zip 19122."), state
        )
        assert first.content is None
        assert [call.name for call in first.tool_calls or []] == ["find_user_id_by_name_zip"]

        result = env.get_response(first.tool_calls[0])
        final, state = agent.generate_next_message(
            MultiToolMessage(role="tool", tool_messages=[result]), state
        )

        assert final.content == "You're verified."
        assert not final.tool_calls
        assert (state.user_turns, state.tool_calls) == (1, 1)
        assert agent.orchestrator is not None
        assert agent.orchestrator.context.verified_user_id == "yusuf_rossi_9620"
        assert agent.orchestrator.transcript[0] == ("assistant", GREETING)
    finally:
        agent.stop()
    assert agent.orchestrator is None


def test_refused_calls_never_reach_tau2() -> None:
    runtime = ScriptedRuntime().script(route(NextStep.CUSTOMER_ORDER), reply("Please verify."))
    runtime.plan(AgentName.CUSTOMER_ORDER, [("get_order_details", {"order_id": "#W2378156"})])
    agent = scripted_agent(runtime)
    state = agent.get_init_state()
    try:
        message, state = agent.generate_next_message(
            UserMessage(role="user", content="Where is order #W2378156?"), state
        )
    finally:
        agent.stop()

    assert message.content == "Please verify."
    assert state.tool_calls == 0
    assert "identity_not_verified" in runtime.tool_results[0][1]


def test_protocol_violations_raise_adapter_errors() -> None:
    agent = scripted_agent(ScriptedRuntime())
    stray = ToolMessage(id="call_1", role="tool", content="{}", requestor="assistant")

    with pytest.raises(AdapterError):
        agent.generate_next_message(stray, None)  # type: ignore[arg-type]

    state = agent.get_init_state()
    try:
        with pytest.raises(AdapterError):
            agent.generate_next_message(
                MultiToolMessage(role="tool", tool_messages=[stray, stray]), state
            )
    finally:
        agent.stop()


def test_registration_is_idempotent_and_builds_the_agent() -> None:
    register()
    register()

    factory = registry.get_agent_factory(AGENT_NAME)
    env = get_environment()
    agent = factory(tools=env.get_tools(), domain_policy=env.get_policy(), llm="ignored")

    assert factory is create_support_ops_agent
    assert isinstance(agent, SupportOpsAgent)
