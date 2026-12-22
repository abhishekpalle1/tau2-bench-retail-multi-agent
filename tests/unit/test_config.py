import pytest
from pydantic import ValidationError

from support_ops.config import DEFAULT_GEMINI_OPENAI_BASE_URL, Settings


def make_settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)


def test_settings_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT_MODEL", "agent-model-id")
    monkeypatch.setenv("USER_SIM_MODEL", "gemini/user-model-id")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key-value")
    monkeypatch.setenv("GEMINI_OPENAI_BASE_URL", "https://provider.example.test/v1/")

    settings = Settings(_env_file=None)

    assert settings.agent_model == "agent-model-id"
    assert settings.user_sim_model == "gemini/user-model-id"
    assert settings.gemini_openai_base_url == "https://provider.example.test/v1/"
    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "gemini-key-value"
    assert "gemini-key-value" not in f"{settings!r} {settings!s}"


def test_blank_values_are_unset_and_base_url_has_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("AGENT_MODEL", "USER_SIM_MODEL", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "")

    settings = Settings(_env_file=None)

    assert settings.agent_model is None
    assert settings.user_sim_model is None
    assert settings.gemini_api_key is None
    assert settings.gemini_openai_base_url == DEFAULT_GEMINI_OPENAI_BASE_URL
    assert settings.app_env == "development"


def test_tracing_defaults_are_disabled_and_need_no_endpoint_checks() -> None:
    settings = make_settings(otel_exporter_otlp_traces_endpoint="ftp://remote.example/x")

    assert settings.tracing_enabled is False
    assert settings.tracing_exporter == "otlp_http"
    assert settings.tracing_sample_ratio == 1.0
    assert settings.otel_service_name == "support-ops"
    assert settings.phoenix_project_name == "support-ops-local"
    assert settings.git_sha is None
    assert settings.otel_exporter_otlp_headers is None


def test_tracing_settings_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACING_ENABLED", "true")
    monkeypatch.setenv("TRACING_EXPORTER", "console")
    monkeypatch.setenv("TRACING_SAMPLE_RATIO", "0.25")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "support-ops-ci")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "https://collector.example/v1/traces")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=Bearer%20hdr-secret")
    monkeypatch.setenv("PHOENIX_PROJECT_NAME", "p8_project")
    monkeypatch.setenv("GIT_SHA", "c220db2")

    settings = Settings(_env_file=None)

    assert settings.tracing_enabled is True
    assert settings.tracing_exporter == "console"
    assert settings.tracing_sample_ratio == 0.25
    assert settings.otlp_trace_headers() == {"authorization": "Bearer hdr-secret"}
    assert settings.git_sha == "c220db2"
    assert "hdr-secret" not in f"{settings!r} {settings!s}"


def test_missing_git_sha_is_allowed_when_tracing_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_SHA", "")

    settings = make_settings(tracing_enabled=True)

    assert settings.git_sha is None


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"otel_exporter_otlp_traces_endpoint": "ftp://127.0.0.1/v1"}, "http\\(s\\) URL"),
        ({"otel_exporter_otlp_traces_endpoint": "http://remote.example/v1"}, "loopback"),
        (
            {"otel_exporter_otlp_traces_endpoint": "https://u:url-secret@host.example/v1"},
            "credentials",
        ),
        ({"otel_exporter_otlp_headers": "no-separator-hdr-secret"}, "key=value"),
        ({"otel_exporter_otlp_headers": "k=hdr-secret,=x"}, "key=value"),
        ({"git_sha": "not-a-sha-secret"}, "GIT_SHA"),
    ],
    ids=["scheme", "remote-http", "credentials", "header-shape", "header-key", "git-sha"],
)
def test_enabled_tracing_rejects_invalid_values_without_echoing_them(
    overrides: dict[str, object], expected: str
) -> None:
    with pytest.raises(ValidationError, match=expected) as excinfo:
        make_settings(tracing_enabled=True, **overrides)

    assert "secret" not in str(excinfo.value)


@pytest.mark.parametrize(
    "overrides",
    [
        {"tracing_exporter": "jaeger"},
        {"tracing_sample_ratio": 1.5},
        {"otel_service_name": "Support Ops"},
        {"phoenix_project_name": "bad name!"},
    ],
    ids=["exporter", "sample-ratio", "service-name", "project-name"],
)
def test_invalid_tracing_field_values_are_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make_settings(**overrides)


@pytest.mark.parametrize(
    "endpoint",
    ["http://127.0.0.1:6006/v1/traces", "http://localhost:6006/v1/traces", "http://[::1]:6006/v"],
)
def test_loopback_http_endpoints_are_accepted(endpoint: str) -> None:
    assert make_settings(
        tracing_enabled=True, otel_exporter_otlp_traces_endpoint=endpoint
    ).tracing_enabled
