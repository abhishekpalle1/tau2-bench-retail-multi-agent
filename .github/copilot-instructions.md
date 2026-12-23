# Repository instructions: multi-agent-customer-support

Source of truth: `docs/architecture.md`. Progress log: `docs/progress.md`.
Read both before any task. If a request conflicts with architecture.md, stop and ask.

## Non-negotiable rules
- Agents reason; deterministic Python orchestrates, gates, and routes.
- τ²-bench (`tau2`, pinned git tag) owns the retail database, tools, policy, user simulator
  and scoring. Never keep a private `RetailDB` copy in the agent; every retail tool call is
  emitted as a τ² `ToolCall` and executed by τ²'s `Environment`.
- Every tool call goes through `ToolRegistry.admit` / `ToolRegistry.complete`. Never add a
  path that calls a retail tool or `search_policy` around the registry.
- Identity and mutation confirmation are enforced in code (`tools/guards.py`,
  `tau2/confirmation.py`), never only in prompts. Identity is locked once verified; IDs,
  orders and payment methods must belong to the verified user; an order must be inspected
  before it is mutated.
- A MUTATE needs a staged action shown to the user by code, an affirmative new user turn
  (deterministic parser) and the Supervisor's `user_confirmed_action`. The Supervisor flag
  can only block. Each approval covers exactly one action.
- Budgets: 4 tool calls per specialist activation, 6 Supervisor steps per user turn.
- Provider clients (AsyncOpenAI, OpenAIChatCompletionsModel) are created only in
  `src/support_ops/agents/model_provider.py`. Use Gemini via its OpenAI-compatible
  endpoint. Do not hard-code `gpt-*` models.
- Do not add LiteLLM as a direct dependency (τ²-bench brings it for its user simulator).
- Never commit secrets; read them from environment variables.
- Telemetry exports full synthetic τ² payloads as OpenInference `input.value` /
  `output.value` when tracing is enabled; it never exports secrets, OTLP headers or
  exception messages. All other attributes stay short labels from the closed `Attr` enum.

## Environment
- No Docker locally. Do not create docker-compose.yml or use testcontainers.
- No database server is needed; τ²'s retail data is vendored in `data/tau2/domains/retail/`
  and `TAU2_DATA_DIR` defaults to the repository `data/` directory.

## Engineering conventions
- Python 3.12, uv, Pydantic v2, OpenAI Agents SDK, OpenTelemetry, τ²-bench v2.0.0.
- Full type hints; must pass `ruff` and `mypy --strict` on `src/`.
- Unit tests: no network or LLM. Offline integration tests: real τ² retail `Environment`
  with scripted agents/users, no network or LLM.
- Live Gemini tests use `@pytest.mark.live_llm` and are excluded from PR CI.
- Keep changes within the requested scope.
- Finish every task by running `make check` / `tasks.ps1 check` and appending to `docs/progress.md`.