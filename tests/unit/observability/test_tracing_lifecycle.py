import asyncio
import logging

import pytest
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import NonRecordingSpan

from span_capture import attrs, exported_text, is_error, is_unset, named, one
from support_ops.config import Settings
from support_ops.observability import tracing
from support_ops.observability.attributes import Attr, EventName, SpanKindLabel
from support_ops.observability.redaction import MAX_PAYLOAD_LENGTH, PAYLOAD_TRUNCATION_MARKER
from support_ops.observability.tracing import (
    RootTraceIndex,
    TracingAlreadyConfiguredError,
    add_event,
    capture_spans,
    configure_tracing,
    record,
    shutdown_tracing,
    span,
    tracing_active,
    tracing_session,
)

HEADER_SENTINEL = "hdr-SENTINEL-7f3a9c"


def _settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)


@pytest.fixture(autouse=True)
def _reset_slot() -> object:
    yield
    if tracing._slot.handle is not None:
        shutdown_tracing(tracing._slot.handle)


def test_disabled_tracing_is_a_noop() -> None:
    assert configure_tracing(_settings()) is None
    assert not tracing_active()

    with span("customer_operation", SpanKindLabel.CHAIN) as current:
        assert not current.is_recording()


def test_configure_uses_a_private_provider_and_restores_noop_on_shutdown() -> None:
    global_provider = trace.get_tracer_provider()

    handle = configure_tracing(_settings(tracing_enabled=True, tracing_exporter="console"))

    assert handle is not None
    assert tracing_active()
    assert trace.get_tracer_provider() is global_provider
    assert handle.provider is not global_provider
    with pytest.raises(TracingAlreadyConfiguredError):
        configure_tracing(_settings(tracing_enabled=True))
    shutdown_tracing(handle)
    assert not tracing_active()


def _run_session_body() -> None:
    with tracing_session(_settings(tracing_enabled=True, tracing_exporter="console")) as handle:
        assert handle is not None
        raise RuntimeError("body")


def test_tracing_session_shuts_down_even_when_the_body_raises() -> None:
    with pytest.raises(RuntimeError, match="body"):
        _run_session_body()
    assert not tracing_active()


def test_span_exception_marks_error_without_message_and_reraises_same_object() -> None:
    error = ValueError("exception-message-SENTINEL")
    with (
        capture_spans() as exporter,
        pytest.raises(ValueError, match="exception-message") as excinfo,
        span("policy.search", SpanKindLabel.RETRIEVER),
    ):
        raise error
    assert excinfo.value is error
    captured = one(exporter, "policy.search")
    assert is_error(captured)
    assert captured.status.description is None
    assert captured.events == ()
    assert attrs(captured)[Attr.ERROR_TYPE] == "ValueError"
    assert "SENTINEL" not in exported_text([captured])


def test_unset_on_exceptions_leave_status_unset() -> None:
    with (
        capture_spans() as exporter,
        pytest.raises(LookupError),
        span("policy.lookup", SpanKindLabel.RETRIEVER, unset_on=(LookupError,)),
    ):
        raise LookupError
    captured = one(exporter, "policy.lookup")
    assert is_unset(captured)
    assert Attr.ERROR_TYPE not in attrs(captured)


def test_cancellation_is_reported_as_cancelled() -> None:
    async def scenario() -> None:
        with span("agent.order_fulfillment", SpanKindLabel.AGENT):
            await asyncio.sleep(10)

    async def main() -> None:
        task = asyncio.create_task(scenario())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with capture_spans() as exporter:
        asyncio.run(main())
    assert attrs(one(exporter, "agent.order_fulfillment"))[Attr.ERROR_TYPE] == "cancelled"


def test_attributes_are_closed_capped_and_none_is_dropped() -> None:
    with (
        capture_spans() as exporter,
        span(
            "customer_operation",
            SpanKindLabel.CHAIN,
            {
                Attr.NEXT_STEP: "x" * 500,
                Attr.INPUT_VALUE: "y" * 500,
                Attr.OUTPUT_VALUE: "z" * (MAX_PAYLOAD_LENGTH + 10),
                Attr.TOOL_ERROR_CODE: None,
                Attr.TOOL_REJECTED_ARG_FIELDS: tuple(f"f{i}" for i in range(20)),
                "free.form": "dropped",  # type: ignore[dict-item]
            },
        ),
    ):
        pass
    exported = attrs(one(exporter, "customer_operation"))
    assert exported[Attr.SPAN_KIND] == "CHAIN"
    assert len(exported[Attr.NEXT_STEP]) == 128
    assert exported[Attr.INPUT_VALUE] == "y" * 500
    assert len(exported[Attr.OUTPUT_VALUE]) == MAX_PAYLOAD_LENGTH
    assert exported[Attr.OUTPUT_VALUE].endswith(PAYLOAD_TRUNCATION_MARKER)
    assert Attr.TOOL_ERROR_CODE not in exported
    assert len(exported[Attr.TOOL_REJECTED_ARG_FIELDS]) == 10
    assert "free.form" not in exported


def test_attribute_builder_failure_never_reaches_the_caller() -> None:
    def broken() -> dict[Attr, str]:
        raise RuntimeError("builder")

    with (
        capture_spans() as exporter,
        span("customer_operation", SpanKindLabel.CHAIN) as current,
    ):
        record(current, broken)
        add_event(current, EventName.FALLBACK_REPLY, {Attr.AGENT: "supervisor"})
    captured = one(exporter, "customer_operation")
    assert is_unset(captured)
    assert [event.name for event in captured.events] == ["support.fallback_reply"]


def test_root_trace_index_keeps_bounded_root_entries_only() -> None:
    index = RootTraceIndex(capacity=2)
    with capture_spans() as exporter:
        for turn in (1, 2, 3):
            with (
                span("tau2.turn", SpanKindLabel.CHAIN, {Attr.TURN_INDEX: turn}),
                span("agent.supervisor", SpanKindLabel.AGENT),
            ):
                pass
    for finished_span in exporter.get_finished_spans():
        index.on_end(finished_span)
    entries = index.entries()
    assert [entry.turn_index for entry in entries] == [2, 3]
    assert all(entry.span_name == "tau2.turn" for entry in entries)
    assert all(len(entry.native_trace_id) == 32 for entry in entries)


def test_resource_omits_missing_git_sha_and_ignores_otel_resource_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "leak=resource-SENTINEL")
    with capture_spans(_settings()) as exporter, span("customer_operation", SpanKindLabel.CHAIN):
        pass
    resource = dict(one(exporter, "customer_operation").resource.attributes)
    assert "support.git_sha" not in resource
    assert "leak" not in resource
    assert resource["service.name"] == "support-ops"
    assert resource["openinference.project.name"] == "support-ops-local"
    assert resource["support.openai_agents.version"] == "0.24.0"

    with capture_spans(_settings(git_sha="c220db2")) as exporter, span("x", SpanKindLabel.CHAIN):
        pass
    assert one(exporter, "x").resource.attributes["support.git_sha"] == "c220db2"


def test_zero_sample_ratio_records_nothing() -> None:
    handle = configure_tracing(
        _settings(tracing_enabled=True, tracing_exporter="console", tracing_sample_ratio=0.0)
    )
    assert handle is not None
    with span("customer_operation", SpanKindLabel.CHAIN) as current:
        assert not current.is_recording()


def _failing_root() -> None:
    with span("customer_operation", SpanKindLabel.CHAIN) as root:
        add_event(root, EventName.FALLBACK_REPLY, {Attr.AGENT: "supervisor"})
        raise RuntimeError(HEADER_SENTINEL)


def test_otlp_header_secret_never_appears_in_telemetry(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payloads: list[bytes] = []

    def fake_export(self: OTLPSpanExporter, spans: list[ReadableSpan]) -> SpanExportResult:
        payloads.append(encode_spans(spans).SerializeToString())
        return SpanExportResult.SUCCESS

    monkeypatch.setattr(OTLPSpanExporter, "export", fake_export)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", f"authorization=Bearer {HEADER_SENTINEL}")
    monkeypatch.setenv("TRACING_ENABLED", "true")
    caplog.set_level(logging.DEBUG)
    settings = Settings(_env_file=None)
    handle = configure_tracing(settings)
    assert handle is not None
    memory = InMemorySpanExporter()
    handle.provider.add_span_processor(SimpleSpanProcessor(memory))

    with pytest.raises(RuntimeError):
        _failing_root()
    shutdown_tracing(handle)

    spans = memory.get_finished_spans()
    assert named(memory, "customer_operation")
    rendered = "\n".join(
        [
            exported_text(spans),
            caplog.text,
            *capsys.readouterr(),
            repr(settings),
            str(settings),
            repr(handle),
        ]
    )
    assert HEADER_SENTINEL not in rendered
    assert payloads
    assert all(HEADER_SENTINEL.encode() not in payload for payload in payloads)


def test_non_recording_helpers_are_safe() -> None:
    noop = NonRecordingSpan(trace.INVALID_SPAN_CONTEXT)
    record(noop, lambda: {Attr.NEXT_STEP: "x"})
    add_event(noop, EventName.MUTATION_STAGED)
