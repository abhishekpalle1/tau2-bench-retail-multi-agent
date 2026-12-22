"""Central application configuration.

Secrets are held as ``SecretStr`` and error messages never echo configured values.
"""

import re
from functools import lru_cache
from typing import Any, Literal, Self
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_OTLP_TRACES_ENDPOINT = "http://127.0.0.1:6006/v1/traces"

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_OTLP_HEADER_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


class TracingConfigError(ValueError):
    """Tracing configuration is invalid. Messages never echo configured values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_env: str = "development"

    agent_model: str | None = None
    gemini_api_key: SecretStr | None = None
    gemini_openai_base_url: str = DEFAULT_GEMINI_OPENAI_BASE_URL
    # LiteLLM model name for tau2's user simulator (for example ``gemini/<model>``).
    user_sim_model: str | None = None

    # Optional, derived, non-authoritative telemetry. Disabled by default; endpoint/header/
    # GIT_SHA checks apply only when tracing is enabled.
    tracing_enabled: bool = False
    tracing_exporter: Literal["otlp_http", "console"] = "otlp_http"
    tracing_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    otel_service_name: str = Field(default="support-ops", pattern=r"^[a-z0-9-]{1,64}$")
    otel_exporter_otlp_traces_endpoint: str = DEFAULT_OTLP_TRACES_ENDPOINT
    otel_exporter_otlp_headers: SecretStr | None = None
    phoenix_project_name: str = Field(default="support-ops-local", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    git_sha: str | None = None

    @field_validator(
        "agent_model",
        "gemini_api_key",
        "user_sim_model",
        "otel_exporter_otlp_headers",
        "git_sha",
        mode="before",
    )
    @classmethod
    def _blank_as_unset(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_enabled_tracing(self) -> Self:
        if not self.tracing_enabled:
            return self
        _validate_otlp_endpoint(self.otel_exporter_otlp_traces_endpoint)
        self.otlp_trace_headers()
        if self.git_sha is not None and not _GIT_SHA_RE.fullmatch(self.git_sha):
            raise TracingConfigError("GIT_SHA must be 7-40 lowercase hexadecimal characters.")
        return self

    def otlp_trace_headers(self) -> dict[str, str]:
        """Parse ``OTEL_EXPORTER_OTLP_HEADERS`` (``key=value,...``) without echoing values."""
        if self.otel_exporter_otlp_headers is None:
            return {}
        headers: dict[str, str] = {}
        for item in self.otel_exporter_otlp_headers.get_secret_value().split(","):
            key, separator, value = item.partition("=")
            key, value = key.strip(), unquote(value.strip())
            if not separator or not _OTLP_HEADER_KEY_RE.fullmatch(key) or not value:
                raise TracingConfigError(
                    "OTEL_EXPORTER_OTLP_HEADERS must be comma-separated key=value pairs."
                )
            headers[key.lower()] = value
        return headers


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def _validate_otlp_endpoint(endpoint: str) -> None:
    try:
        parts = urlsplit(endpoint)
        host = parts.hostname
    except ValueError:
        raise TracingConfigError("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT is not a valid URL.") from None
    if parts.scheme not in {"http", "https"} or not host:
        raise TracingConfigError("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT must be an http(s) URL.")
    if parts.username is not None or parts.password is not None:
        raise TracingConfigError("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT must not embed credentials.")
    if parts.scheme == "http" and host.lower() not in _LOOPBACK_HOSTS:
        raise TracingConfigError(
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT may use plain http only for a loopback host."
        )
