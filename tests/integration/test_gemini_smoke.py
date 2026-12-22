"""Live smoke tests for Gemini through the OpenAI Agents SDK.

Requires GEMINI_API_KEY and AGENT_MODEL. Skipped when GEMINI_API_KEY is absent and excluded
from PR CI (``-m "not live_llm"``). Also checks that Gemini accepts the Supervisor's
structured-output schema and a governed tool's model-facing schema.
"""

import secrets

import pytest
from agents import Agent, Runner, ToolCallItem, function_tool
from pydantic import BaseModel

from support_ops.agents.contracts import NextStep, SupervisorDecision
from support_ops.agents.model_provider import build_chat_model, configure_agents_sdk
from support_ops.agents.tool_adapter import build_function_tool
from support_ops.config import Settings, get_settings
from support_ops.tools.catalog import build_tool_registry

pytestmark = [
    pytest.mark.live_llm,
    pytest.mark.skipif(get_settings().gemini_api_key is None, reason="GEMINI_API_KEY is not set"),
]


class CityFact(BaseModel):
    city: str
    country: str


@pytest.fixture(scope="module")
def live_settings() -> Settings:
    settings = get_settings()
    if not settings.agent_model:
        pytest.fail("Live Gemini smoke tests require AGENT_MODEL", pytrace=False)
    configure_agents_sdk()
    return settings


@pytest.mark.asyncio
async def test_basic_generation(live_settings: Settings) -> None:
    agent = Agent(
        name="smoke_generation",
        instructions="Reply with exactly one word: PONG",
        model=build_chat_model(live_settings),
    )

    result = await Runner.run(agent, "Ping.")

    assert isinstance(result.final_output, str)
    assert "PONG" in result.final_output.upper()


@pytest.mark.asyncio
async def test_structured_output(live_settings: Settings) -> None:
    agent = Agent(
        name="smoke_structured_output",
        instructions="Extract the city mentioned by the user and the country it is in.",
        model=build_chat_model(live_settings),
        output_type=CityFact,
    )

    result = await Runner.run(agent, "I just got back from visiting the Eiffel Tower in Paris.")

    fact = result.final_output_as(CityFact, raise_if_incorrect_type=True)
    assert fact.city.strip().lower() == "paris"
    assert "france" in fact.country.lower()


@pytest.mark.asyncio
async def test_function_tool_call(live_settings: Settings) -> None:
    # A random value proves the answer came from the tool rather than the model.
    expected_code = secrets.token_hex(4)
    calls: list[str] = []

    @function_tool
    def lookup_verification_code(label: str) -> str:
        """Return the verification code registered for a label.

        Args:
            label: The label whose verification code is requested.
        """
        calls.append(label)
        return expected_code

    agent = Agent(
        name="smoke_tool_call",
        instructions=(
            "You cannot know verification codes yourself. Always call "
            "lookup_verification_code, then reply with only the code it returns."
        ),
        model=build_chat_model(live_settings),
        tools=[lookup_verification_code],
    )

    result = await Runner.run(agent, "What is the verification code for the label 'smoke'?")

    assert calls, "the function tool was not executed"
    assert any(isinstance(item, ToolCallItem) for item in result.new_items)
    assert expected_code in str(result.final_output)


@pytest.mark.asyncio
async def test_supervisor_decision_schema(live_settings: Settings) -> None:
    agent = Agent(
        name="smoke_supervisor",
        instructions=(
            "You route customer-support turns. The customer has not been authenticated, so "
            "route to customer_order with a task brief to look them up by email."
        ),
        model=build_chat_model(live_settings),
        output_type=SupervisorDecision,
    )

    result = await Runner.run(agent, "Customer: Hi, my email is jane@example.com.")

    decision = result.final_output_as(SupervisorDecision, raise_if_incorrect_type=True)
    assert decision.next_step is NextStep.CUSTOMER_ORDER
    assert decision.user_confirmed_action is False


@pytest.mark.asyncio
async def test_governed_tool_schema_is_accepted(live_settings: Settings) -> None:
    spec = build_tool_registry().spec("get_order_details")
    assert spec is not None
    seen: list[str] = []

    async def invoker(name: str, raw_arguments: str) -> str:
        seen.append(raw_arguments)
        return '{"order_id": "#W0000001", "status": "pending"}'

    agent = Agent(
        name="smoke_governed_tool",
        instructions="Look up the order the user mentions, then report its status in one word.",
        model=build_chat_model(live_settings),
        tools=[build_function_tool(spec, invoker)],
    )

    result = await Runner.run(agent, "What is the status of order #W0000001?")

    assert seen
    assert "#W0000001" in seen[0]
    assert "pending" in str(result.final_output).lower()
