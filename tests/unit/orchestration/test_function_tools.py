"""Model-facing function tools: simplified strict schemas, every call routed to the invoker."""

import json
from typing import Any, cast

import pytest

from support_ops.agents.tool_adapter import _simplify, build_function_tool, model_facing_schema
from support_ops.tools.catalog import build_tool_specs
from support_ops.tools.spec import ToolName


def keys_anywhere(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node) | {key for value in node.values() for key in keys_anywhere(value)}
    if isinstance(node, list):
        return {key for value in node for key in keys_anywhere(value)}
    return set()


@pytest.mark.parametrize("name", list(ToolName))
def test_model_schema_is_strict_and_hides_regex_and_length_keywords(name: ToolName) -> None:
    spec = build_tool_specs()[name]
    schema = model_facing_schema(spec)
    contract = spec.args_model.model_json_schema()

    assert schema["additionalProperties"] is False
    assert set(schema.get("properties", {})) == set(contract.get("properties", {}))
    assert set(schema.get("required", [])) == set(contract.get("properties", {}))
    assert not keys_anywhere(schema) & {"pattern", "minLength", "maxLength"}


def test_property_names_that_look_like_keywords_are_kept() -> None:
    schema = {
        "type": "object",
        "title": "Args",
        "properties": {"title": {"type": "string", "title": "Title", "pattern": "^x$"}},
    }

    assert _simplify(schema) == {
        "type": "object",
        "properties": {"title": {"type": "string"}},
    }


@pytest.mark.asyncio
async def test_function_tool_forwards_raw_arguments_to_the_invoker() -> None:
    calls: list[tuple[str, str]] = []

    async def invoker(name: str, raw: str) -> str:
        calls.append((name, raw))
        return "governed"

    tool = build_function_tool(build_tool_specs()[ToolName.CALCULATE], invoker)
    raw = json.dumps({"expression": "2*3"})

    assert tool.strict_json_schema is True
    assert await tool.on_invoke_tool(cast(Any, None), raw) == "governed"
    assert calls == [("calculate", raw)]
