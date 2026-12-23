"""``llm.*`` spans carry the prompt and the model output as OpenInference payloads."""

import json

import pytest
from agents import Agent, RunContextWrapper
from agents.items import ModelResponse
from agents.usage import Usage
from openai.types.responses import ResponseOutputMessage, ResponseOutputText

from span_capture import attrs, one
from support_ops.observability.attributes import Attr
from support_ops.observability.model_hooks import ModelCallHooks
from support_ops.observability.tracing import capture_spans
from support_ops.tools.spec import AgentName


@pytest.mark.asyncio
async def test_llm_span_carries_the_prompt_and_the_model_output() -> None:
    hooks = ModelCallHooks(agent=AgentName.SUPERVISOR, model_name="gemini-test")
    context: RunContextWrapper[None] = RunContextWrapper(context=None)
    agent: Agent[None] = Agent(name="supervisor")
    input_items = [{"role": "user", "content": "Customer: where is order #W2417020?"}]
    reply = ResponseOutputMessage(
        id="msg_1",
        type="message",
        role="assistant",
        status="completed",
        content=[ResponseOutputText(type="output_text", text='{"next_step": "x"}', annotations=[])],
    )
    usage = Usage(requests=1, input_tokens=10, output_tokens=5, total_tokens=15)

    with capture_spans() as exporter:
        await hooks.on_llm_start(context, agent, "You are the Supervisor.", input_items)
        await hooks.on_llm_end(
            context, agent, ModelResponse(output=[reply], usage=usage, response_id=None)
        )

    exported = attrs(one(exporter, "llm.supervisor"))
    assert exported[Attr.INPUT_MIME_TYPE] == "application/json"
    assert json.loads(exported[Attr.INPUT_VALUE]) == {
        "system_prompt": "You are the Supervisor.",
        "input": input_items,
    }
    assert exported[Attr.OUTPUT_MIME_TYPE] == "application/json"
    output = json.loads(exported[Attr.OUTPUT_VALUE])
    assert output[0]["content"][0]["text"] == '{"next_step": "x"}'
    assert exported[Attr.LLM_TOKENS_TOTAL] == 15
