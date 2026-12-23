"""Closed vocabulary of span names, span kinds, events and attribute keys.

Every exported attribute key is a member of ``Attr``. Telemetry is derived and
non-authoritative; nothing here is read back by production code. ``PAYLOAD_ATTRS`` carry
full synthetic τ² retail text; every other attribute is a short capped label.
"""

from enum import StrEnum


class SpanKindLabel(StrEnum):
    """OpenInference ``openinference.span.kind`` values used by this repository."""

    CHAIN = "CHAIN"
    AGENT = "AGENT"
    LLM = "LLM"
    TOOL = "TOOL"
    RETRIEVER = "RETRIEVER"


class SpanName(StrEnum):
    """Fixed span names. Agent, LLM and tool spans add a closed suffix (see helpers)."""

    TURN = "tau2.turn"
    POLICY_SEARCH = "policy.search"


class EventName(StrEnum):
    MUTATION_STAGED = "support.mutation_staged"
    FALLBACK_REPLY = "support.fallback_reply"


class Attr(StrEnum):
    """Every attribute key this repository may export."""

    # Generic
    SPAN_KIND = "openinference.span.kind"
    ERROR_TYPE = "error.type"

    # OpenInference payloads (full text, shown in Phoenix's Input / Output tabs)
    INPUT_VALUE = "input.value"
    INPUT_MIME_TYPE = "input.mime_type"
    OUTPUT_VALUE = "output.value"
    OUTPUT_MIME_TYPE = "output.mime_type"

    # Episode turn (root)
    TURN_INDEX = "support.turn.index"
    TURN_OUTCOME = "support.turn.outcome"
    SUPERVISOR_STEPS = "support.turn.supervisor_steps"
    TURN_TOOL_CALLS = "support.turn.tool_calls"
    IDENTITY_VERIFIED = "support.identity_verified"
    CONFIRMATION_PENDING = "support.confirmation_pending"
    ESCALATED = "support.escalated"

    # Agents (agent.*)
    AGENT = "support.agent"
    NEXT_STEP = "support.supervisor.next_step"
    SUPERVISOR_CONFIRMED = "support.supervisor.user_confirmed_action"
    AGENT_STATUS = "support.agent.status"
    AGENT_TOOL_CALLS = "support.agent.tool_calls"

    # Model calls (llm.*)
    LLM_MODEL_NAME = "llm.model_name"
    LLM_PROVIDER = "llm.provider"
    LLM_REQUEST_INDEX = "support.llm.request_index"
    LLM_SDK_REQUESTS = "support.llm.sdk_requests"
    LLM_TOKENS_PROMPT = "llm.token_count.prompt"
    LLM_TOKENS_COMPLETION = "llm.token_count.completion"
    LLM_TOKENS_TOTAL = "llm.token_count.total"

    # Tools (tool.*)
    TOOL_NAME = "tool.name"
    TOOL_SEQUENCE = "support.tool.sequence"
    TOOL_SIDE_EFFECT = "support.tool.side_effect"
    TOOL_EXECUTION = "support.tool.execution"
    TOOL_DISPOSITION = "support.tool.disposition"
    TOOL_ERROR_CODE = "support.tool.error_code"
    TOOL_REJECTED_ARG_FIELDS = "support.tool.rejected_arg_fields"
    TOOL_REJECTED_ARG_UNKNOWN_COUNT = "support.tool.rejected_arg_unknown_count"

    # Policy retrieval
    POLICY_RESULT_COUNT = "support.policy.result_count"


class MimeType(StrEnum):
    """OpenInference ``input.mime_type`` / ``output.mime_type`` values."""

    TEXT = "text/plain"
    JSON = "application/json"


PAYLOAD_ATTRS: frozenset[Attr] = frozenset({Attr.INPUT_VALUE, Attr.OUTPUT_VALUE})


class ResourceAttr(StrEnum):
    SERVICE_NAME = "service.name"
    SERVICE_VERSION = "service.version"
    DEPLOYMENT_ENVIRONMENT = "deployment.environment.name"
    PROJECT_NAME = "openinference.project.name"
    GIT_SHA = "support.git_sha"
    OPENAI_AGENTS_VERSION = "support.openai_agents.version"


LLM_PROVIDER_NAME = "google"
UNKNOWN_TOOL_SPAN_SUFFIX = "unknown"


def agent_span_name(agent: str) -> str:
    return f"agent.{agent}"


def llm_span_name(agent: str) -> str:
    return f"llm.{agent}"


def tool_span_name(tool_name: str | None) -> str:
    return f"tool.{tool_name or UNKNOWN_TOOL_SPAN_SUFFIX}"
