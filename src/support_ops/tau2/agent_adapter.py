"""τ²-bench ``HalfDuplexAgent`` adapter around ``SupportOrchestrator``.

τ² drives the agent synchronously, one message at a time, and executes tool calls against
its own environment database. The orchestrator is async and may issue several tool calls in
one user turn, so it runs on a private event loop thread. Every admitted environment call
is surfaced to τ² as an ``AssistantMessage`` with exactly one ``ToolCall``; τ²'s
``ToolMessage`` resumes the waiting call. The turn's final reply becomes a text message.
"""

import asyncio
import itertools
import logging
import queue
import threading
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from concurrent import futures
from concurrent.futures import Future as ConcurrentFuture
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Any, Final

from tau2.agent.base_agent import HalfDuplexAgent, ValidAgentInputMessage
from tau2.data_model.message import (
    AssistantMessage,
    Message,
    MultiToolMessage,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from tau2.environment.tool import Tool
from tau2.registry import registry

from support_ops.agents.contracts import SupervisorDecision
from support_ops.agents.definitions import SpecialistDefinition
from support_ops.agents.orchestrator import SupportOrchestrator
from support_ops.agents.runtime import AgentRuntime, ToolInvoker
from support_ops.observability.redaction import safe_error_type
from support_ops.tau2.context import Tau2RetailContext

_logger = logging.getLogger(__name__)

AGENT_NAME: Final = "support_ops"
DEFAULT_RESPONSE_TIMEOUT_SECONDS: Final = 900.0
_SHUTDOWN_TIMEOUT_SECONDS: Final = 10.0

type RuntimeFactory = Callable[[Tau2RetailContext], AbstractAsyncContextManager[AgentRuntime]]


@asynccontextmanager
async def default_runtime(context: Tau2RetailContext) -> AsyncIterator[AgentRuntime]:
    """Gemini-backed SDK runtime; imported lazily so offline use needs no provider config."""
    from support_ops.agents.model_provider import open_chat_model
    from support_ops.agents.sdk_runtime import SdkAgentRuntime
    from support_ops.config import get_settings

    async with open_chat_model(get_settings()) as model:
        yield SdkAgentRuntime(model=model, policy=context.policy)


class AdapterError(RuntimeError):
    """The τ² message protocol was violated or the orchestrator failed."""


@dataclass(frozen=True, slots=True)
class _ToolCallEvent:
    call: ToolCall


@dataclass(frozen=True, slots=True)
class _ReplyEvent:
    text: str


@dataclass(frozen=True, slots=True)
class _FailureEvent:
    error: BaseException


type _Event = _ToolCallEvent | _ReplyEvent | _FailureEvent


@dataclass(slots=True)
class SupportOpsAgentState:
    """τ²-visible state; the episode itself lives in the orchestrator's context."""

    user_turns: int = 0
    tool_calls: int = 0


class _LazyRuntime:
    """Opens the real runtime on first use, inside the adapter's event loop."""

    def __init__(
        self, factory: RuntimeFactory, context: Tau2RetailContext, stack: AsyncExitStack
    ) -> None:
        self._factory = factory
        self._context = context
        self._stack = stack
        self._runtime: AgentRuntime | None = None

    async def _get(self) -> AgentRuntime:
        if self._runtime is None:
            self._runtime = await self._stack.enter_async_context(self._factory(self._context))
        return self._runtime

    async def decide(self, brief: str) -> SupervisorDecision:
        return await (await self._get()).decide(brief)

    async def run_specialist(
        self, definition: SpecialistDefinition, task_brief: str, invoker: ToolInvoker
    ) -> str:
        return await (await self._get()).run_specialist(definition, task_brief, invoker)


class _AdapterGateway:
    """``EnvGateway`` that hands each call to τ² and awaits its ``ToolMessage``."""

    def __init__(self, emit: Callable[[_Event], None]) -> None:
        self._emit = emit
        self._lock = asyncio.Lock()
        self._ids = itertools.count(1)
        self._pending: tuple[str, asyncio.Future[tuple[str, bool]]] | None = None

    @property
    def waiting(self) -> bool:
        return self._pending is not None

    async def execute(self, tool_name: str, arguments: Mapping[str, Any]) -> tuple[str, bool]:
        async with self._lock:
            call = ToolCall(
                id=f"call_{next(self._ids)}",
                name=tool_name,
                arguments=dict(arguments),
                requestor="assistant",
            )
            future: asyncio.Future[tuple[str, bool]] = asyncio.get_running_loop().create_future()
            self._pending = (call.id, future)
            try:
                self._emit(_ToolCallEvent(call))
                return await future
            finally:
                self._pending = None

    def resolve(self, message: ToolMessage) -> None:
        """Runs on the adapter loop: deliver τ²'s result to the waiting call."""
        if self._pending is None:
            raise AdapterError("Received a tool result while no tool call was pending.")
        call_id, future = self._pending
        if message.id and message.id != call_id:
            future.set_exception(AdapterError("Tool result id does not match the pending call."))
            return
        future.set_result((message.content or "", bool(message.error)))


class SupportOpsAgent(HalfDuplexAgent[SupportOpsAgentState]):
    """Supervisor + 4 specialists, governed by ``ToolRegistry``, as a τ² half-duplex agent."""

    def __init__(
        self,
        tools: list[Tool],
        domain_policy: str,
        *,
        runtime_factory: RuntimeFactory = default_runtime,
        response_timeout: float = DEFAULT_RESPONSE_TIMEOUT_SECONDS,
    ) -> None:
        super().__init__(tools=tools, domain_policy=domain_policy)
        self._runtime_factory = runtime_factory
        self._response_timeout = response_timeout
        self._outbox: queue.Queue[_Event] = queue.Queue()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stack: AsyncExitStack | None = None
        self._gateway: _AdapterGateway | None = None
        self._orchestrator: SupportOrchestrator | None = None
        self._turn: ConcurrentFuture[None] | None = None

    # --- τ² interface -------------------------------------------------------------------

    def get_init_state(self, message_history: list[Message] | None = None) -> SupportOpsAgentState:
        self._shutdown()
        loop = self._start_loop()
        context = Tau2RetailContext.from_tau2_tools(self.tools, self.domain_policy)
        self._stack = AsyncExitStack()
        self._gateway = self._run_on_loop(self._make_gateway(), loop)
        self._orchestrator = SupportOrchestrator(
            runtime=_LazyRuntime(self._runtime_factory, context, self._stack),
            context=context,
            gateway=self._gateway,
        )
        for message in message_history or []:
            if isinstance(message, AssistantMessage) and message.has_text_content():
                self._orchestrator.note_assistant_message(message.content or "")
            elif isinstance(message, UserMessage) and message.has_text_content():
                self._orchestrator.transcript.append(("user", message.content or ""))
        return SupportOpsAgentState()

    def generate_next_message(
        self, message: ValidAgentInputMessage, state: SupportOpsAgentState
    ) -> tuple[AssistantMessage, SupportOpsAgentState]:
        loop, gateway, orchestrator = self._require_started()
        if isinstance(message, UserMessage):
            if self._turn is not None and not self._turn.done():
                raise AdapterError("A user message arrived while a tool result was expected.")
            state.user_turns += 1
            self._turn = asyncio.run_coroutine_threadsafe(
                self._drive_turn(orchestrator, message.content or ""), loop
            )
        elif isinstance(message, (ToolMessage, MultiToolMessage)):
            results = message.tool_messages if isinstance(message, MultiToolMessage) else [message]
            if len(results) != 1:
                raise AdapterError("Exactly one tool result is expected per tool call.")
            self._run_on_loop(self._resolve(gateway, results[0]), loop)
        else:
            raise AdapterError(f"Unsupported message type: {type(message).__name__}.")
        return self._next_assistant_message(state), state

    def stop(
        self,
        message: ValidAgentInputMessage | None = None,
        state: SupportOpsAgentState | None = None,
    ) -> None:
        self._shutdown()

    def set_seed(self, seed: int) -> None:
        # Sampling is configured on the model provider; nothing here is seeded.
        self.seed = seed

    @property
    def orchestrator(self) -> SupportOrchestrator | None:
        return self._orchestrator

    # --- loop plumbing ------------------------------------------------------------------

    def _start_loop(self) -> asyncio.AbstractEventLoop:
        loop = asyncio.new_event_loop()
        thread = threading.Thread(
            target=loop.run_forever, name="support-ops-agent-loop", daemon=True
        )
        thread.start()
        self._loop, self._thread = loop, thread
        return loop

    def _require_started(
        self,
    ) -> tuple[asyncio.AbstractEventLoop, _AdapterGateway, SupportOrchestrator]:
        if self._loop is None or self._gateway is None or self._orchestrator is None:
            raise AdapterError("get_init_state must be called before generate_next_message.")
        return self._loop, self._gateway, self._orchestrator

    def _run_on_loop[T](
        self, coroutine: Coroutine[Any, Any, T], loop: asyncio.AbstractEventLoop
    ) -> T:
        return asyncio.run_coroutine_threadsafe(coroutine, loop).result(
            timeout=self._response_timeout
        )

    async def _make_gateway(self) -> _AdapterGateway:
        return _AdapterGateway(self._outbox.put)

    @staticmethod
    async def _resolve(gateway: _AdapterGateway, message: ToolMessage) -> None:
        gateway.resolve(message)

    async def _drive_turn(self, orchestrator: SupportOrchestrator, text: str) -> None:
        try:
            reply = await orchestrator.handle_user_turn(text)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            self._outbox.put(_FailureEvent(exc))
            raise
        self._outbox.put(_ReplyEvent(reply))

    def _next_assistant_message(self, state: SupportOpsAgentState) -> AssistantMessage:
        try:
            event = self._outbox.get(timeout=self._response_timeout)
        except queue.Empty as exc:
            raise AdapterError("The orchestrator did not respond in time.") from exc
        if not isinstance(event, _ToolCallEvent) and self._turn is not None:
            # The turn's last event is emitted just before its future completes; settle it
            # so the next user message is not mistaken for an overlapping turn.
            futures.wait([self._turn], timeout=_SHUTDOWN_TIMEOUT_SECONDS)
        if isinstance(event, _FailureEvent):
            raise AdapterError("The orchestrator failed during the turn.") from event.error
        if isinstance(event, _ToolCallEvent):
            state.tool_calls += 1
            return AssistantMessage(role="assistant", tool_calls=[event.call], cost=0.0)
        return AssistantMessage(role="assistant", content=event.text, cost=0.0)

    def _shutdown(self) -> None:
        loop, thread = self._loop, self._thread
        if loop is None:
            return
        if self._turn is not None and not self._turn.done():
            self._turn.cancel()
        if self._stack is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(self._stack.aclose(), loop).result(
                    timeout=_SHUTDOWN_TIMEOUT_SECONDS
                )
            except Exception as exc:
                # Best-effort cleanup at episode end; never mask τ²'s own termination.
                _logger.warning("Runtime cleanup failed: %s", safe_error_type(exc))
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=_SHUTDOWN_TIMEOUT_SECONDS)
        if not loop.is_running():
            loop.close()
        self._loop = self._thread = None
        self._stack = self._gateway = self._orchestrator = self._turn = None
        self._outbox = queue.Queue()


def create_support_ops_agent(tools: list[Tool], domain_policy: str, **_: Any) -> SupportOpsAgent:
    """τ² agent factory. τ²'s ``llm``/``llm_args`` are ignored: models come from config."""
    return SupportOpsAgent(tools=tools, domain_policy=domain_policy)


def register() -> None:
    """Register the agent factory with τ²'s registry (idempotent)."""
    if registry.get_agent_factory(AGENT_NAME) is None:
        registry.register_agent_factory(create_support_ops_agent, AGENT_NAME)
