"""Pure mappers from application records to closed, short telemetry label attributes.

Records stay authoritative; these functions only derive enums, counts and flags. Full
payloads (arguments, results, messages) are attached separately as OpenInference
``input.value`` / ``output.value`` by the span owners, never by these mappers.
"""

from support_ops.observability.attributes import Attr
from support_ops.observability.tracing import Attributes
from support_ops.tools.contracts import ARGS_MODELS
from support_ops.tools.spec import ToolCallRecord


def tool_call_attributes(record: ToolCallRecord) -> Attributes:
    """Closed attribute view of one ``ToolCallRecord``.

    Rejected argument names are kept only when declared by the tool's contract; any other
    (model-invented) names are only counted.
    """
    declared = (
        frozenset(ARGS_MODELS[record.tool_name].model_fields)
        if record.tool_name is not None
        else frozenset()
    )
    known = tuple(name for name in record.rejected_fields if name in declared)
    return {
        Attr.TOOL_NAME: record.tool_name.value if record.tool_name is not None else None,
        Attr.TOOL_SEQUENCE: record.sequence,
        Attr.AGENT: record.agent.value,
        Attr.TOOL_SIDE_EFFECT: (
            record.side_effect.value if record.side_effect is not None else None
        ),
        Attr.TOOL_EXECUTION: record.execution.value if record.execution is not None else None,
        Attr.TOOL_DISPOSITION: record.disposition.value,
        Attr.TOOL_ERROR_CODE: record.error_code.value if record.error_code is not None else None,
        Attr.TOOL_REJECTED_ARG_FIELDS: known or None,
        Attr.TOOL_REJECTED_ARG_UNKNOWN_COUNT: (
            len(record.rejected_fields) - len(known) if record.rejected_fields else None
        ),
    }
