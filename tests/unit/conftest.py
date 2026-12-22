import pytest

CONFIG_ENV_VARS = (
    "APP_ENV",
    "AGENT_MODEL",
    "USER_SIM_MODEL",
    "GEMINI_API_KEY",
    "GEMINI_OPENAI_BASE_URL",
    "TRACING_ENABLED",
    "TRACING_EXPORTER",
    "TRACING_SAMPLE_RATIO",
    "OTEL_SERVICE_NAME",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_HEADERS",
    "PHOENIX_PROJECT_NAME",
    "GIT_SHA",
)


@pytest.fixture(autouse=True)
def _isolated_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unit tests never see the process environment's (or CI's) configuration values."""
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
