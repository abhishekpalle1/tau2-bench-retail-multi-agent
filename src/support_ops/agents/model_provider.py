"""Model provider: how Gemini and model infrastructure are constructed.

The single provider-construction boundary: builds the OpenAI-compatible Gemini client, the
Agents SDK chat model, and the SDK provider configuration. Model identifiers come only from
configuration. It performs no orchestration.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from agents import OpenAIChatCompletionsModel, set_tracing_disabled
from openai import AsyncOpenAI

from support_ops.config import Settings

# Alias so other modules need not import the SDK or ``openai`` to type a chat model.
ChatModel = OpenAIChatCompletionsModel


class ProviderConfigError(RuntimeError):
    """Provider configuration is missing or invalid."""


def configure_agents_sdk() -> None:
    # The SDK's default trace exporter targets OpenAI's platform, so SDK tracing stays off.
    # Repository-owned OpenTelemetry spans (support_ops.observability) cover model calls.
    set_tracing_disabled(True)


def build_gemini_client(settings: Settings) -> AsyncOpenAI:
    if settings.gemini_api_key is None:
        raise ProviderConfigError("GEMINI_API_KEY is not set.")
    return AsyncOpenAI(
        api_key=settings.gemini_api_key.get_secret_value(),
        base_url=settings.gemini_openai_base_url,
    )


def build_chat_model(
    settings: Settings,
    *,
    model: str | None = None,
    client: AsyncOpenAI | None = None,
) -> OpenAIChatCompletionsModel:
    """Wrap a configured Gemini model (``AGENT_MODEL`` unless overridden) for the Agents SDK."""
    model_id = model or settings.agent_model
    if not model_id:
        raise ProviderConfigError("AGENT_MODEL is not set.")
    return OpenAIChatCompletionsModel(
        model=model_id,
        openai_client=client or build_gemini_client(settings),
    )


@asynccontextmanager
async def open_gemini_client(settings: Settings) -> AsyncIterator[AsyncOpenAI]:
    """A Gemini client that is closed, awaited, before this scope exits.

    The async client is bound to the event loop that first uses it, so it must be closed
    by the coroutine that owns it while that loop is still running; the client's finalizer
    cannot do this safely.
    """
    client = build_gemini_client(settings)
    try:
        yield client
    finally:
        await client.close()


@asynccontextmanager
async def open_chat_model(
    settings: Settings,
    *,
    model: str | None = None,
    client: AsyncOpenAI | None = None,
) -> AsyncIterator[ChatModel]:
    """Chat model whose Gemini client is closed, awaited, before this scope exits.

    An injected ``client`` stays owned by its caller and is not closed here.
    """
    if client is not None:
        yield build_chat_model(settings, model=model, client=client)
        return
    async with open_gemini_client(settings) as owned:
        yield build_chat_model(settings, model=model, client=owned)
