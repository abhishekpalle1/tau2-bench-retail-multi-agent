"""OpenAI Agents SDK ``FunctionTool``s that route every call through the ``ToolInvoker``.

The model sees a simplified JSON schema (no regex/length keywords, which Gemini's
OpenAI-compatible endpoint may reject); the registry still validates every call against the
full strict Pydantic contract.
"""

from typing import Any

from agents.strict_schema import ensure_strict_json_schema
from agents.tool import FunctionTool
from agents.tool_context import ToolContext

from support_ops.agents.runtime import ToolInvoker
from support_ops.tools.spec import ToolSpec

_MODEL_HIDDEN_KEYWORDS = frozenset({"pattern", "minLength", "maxLength", "title"})
_NAME_MAPS = frozenset({"properties", "$defs"})


def _simplify(node: Any, *, names: bool = False) -> Any:
    """Drop hidden keywords; keys of ``properties``/``$defs`` maps are names, kept as is."""
    if isinstance(node, dict):
        return {
            key: _simplify(value, names=not names and key in _NAME_MAPS)
            for key, value in node.items()
            if names or key not in _MODEL_HIDDEN_KEYWORDS
        }
    if isinstance(node, list):
        return [_simplify(value) for value in node]
    return node


def model_facing_schema(spec: ToolSpec) -> dict[str, Any]:
    return ensure_strict_json_schema(_simplify(spec.args_model.model_json_schema()))


def build_function_tool(spec: ToolSpec, invoker: ToolInvoker) -> FunctionTool:
    name = spec.name.value

    async def _invoke(ctx: ToolContext[Any], raw_arguments: str) -> str:
        return await invoker(name, raw_arguments)

    return FunctionTool(
        name=name,
        description=spec.description,
        params_json_schema=model_facing_schema(spec),
        on_invoke_tool=_invoke,
        strict_json_schema=True,
    )
