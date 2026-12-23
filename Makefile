# Linux/Codespaces/CI task runner. Windows developers use tasks.ps1 (GNU Make not required).

UV_RUN := uv run --locked

# Local Phoenix runs isolated through uvx; it is never a project dependency (keep in sync
# with $PhoenixVersion in tasks.ps1).
PHOENIX_VERSION := 21.0.0
# Phoenix 21.0.0 imports opentelemetry.sdk._logs.LoggingHandler, removed in opentelemetry-sdk 1.46.
PHOENIX_OTEL_SDK := opentelemetry-sdk<1.46
PHOENIX_PYTHON := 3.12
PHOENIX_URL := http://127.0.0.1:6006
PHOENIX_WORKING_DIR ?= $(HOME)/.local/share/support-ops/phoenix

.PHONY: help lock install lint format typecheck test test-unit test-live check tau2-run \
	observability-start observability-smoke

help:
	@echo "Targets: lock install lint format typecheck test test-unit test-live check"
	@echo "  tau2-run ARGS=\"--num-tasks 5\": PAID run of the support_ops agent on tau2 retail"
	@echo "Observability (local Phoenix via uvx): observability-start observability-smoke"

lock:
	uv lock

install:
	uv sync --locked

lint:
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .

format:
	$(UV_RUN) ruff format .
	$(UV_RUN) ruff check --fix .

typecheck:
	$(UV_RUN) mypy

# Unit tests plus the offline tau2 integration tests (no network, no LLM).
test:
	$(UV_RUN) pytest -m "not live_llm"

test-unit:
	$(UV_RUN) pytest tests/unit -m "not live_llm"

test-live:
	RUN_LIVE_LLM=1 $(UV_RUN) pytest -m live_llm -rA

check: lint typecheck test

# PAID: the support_ops agent and tau2's user simulator both call Gemini. Never run by
# check/test. Extra tau2 flags via ARGS, e.g. ARGS="--num-tasks 5 --max-concurrency 1".
tau2-run:
	$(UV_RUN) python -m support_ops.tau2 run --domain retail $(ARGS)

# Local Phoenix (never run by check/test). tau2-run traces to it when TRACING_ENABLED=true (.env).
observability-start:
	mkdir -p "$(PHOENIX_WORKING_DIR)"
	PHOENIX_WORKING_DIR="$(PHOENIX_WORKING_DIR)" \
	PHOENIX_SQL_DATABASE_URL="sqlite:///$(PHOENIX_WORKING_DIR)/phoenix.db" \
	PHOENIX_HOST=127.0.0.1 PHOENIX_PORT=6006 \
	PHOENIX_ALLOW_EXTERNAL_RESOURCES=false PHOENIX_TELEMETRY_ENABLED=false \
	PHOENIX_DISABLE_AGENT_ASSISTANT=true PHOENIX_AGENTS_DISABLE_BASH=true \
	PHOENIX_ALLOWED_SANDBOX_PROVIDERS=NONE PHOENIX_ENABLE_MCP_SERVER=false \
	uvx --python $(PHOENIX_PYTHON) --from "arize-phoenix==$(PHOENIX_VERSION)" --with "$(PHOENIX_OTEL_SDK)" phoenix serve

observability-smoke:
	@test "$$(curl -fsS --max-time 5 $(PHOENIX_URL)/arize_phoenix_version)" = "$(PHOENIX_VERSION)" \
		|| (echo "Phoenix $(PHOENIX_VERSION) is not reachable at $(PHOENIX_URL); run make observability-start" && exit 1)
	@echo "Phoenix $(PHOENIX_VERSION) is up at $(PHOENIX_URL). With TRACING_ENABLED=true in .env, trace a run: make tau2-run ARGS=\"--task-ids 0\""
