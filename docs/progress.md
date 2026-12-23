# Build Progress

Each task appends: what was built, decisions made, known gaps, verified versions.
Source of truth for design is [architecture.md](./architecture.md).

## 2026-12-22: Baseline (log reset)
- Current state at `a9d6d66`: `support_ops` runs natively on tau2-bench v2.0.0 retail
  (vendored data in `data/tau2/`), five agents (Supervisor + four specialists) over Gemini,
  one governed `ToolRegistry`, deterministic identity/confirmation guards, OpenTelemetry
  observability. See `docs/architecture.md` and `docs/observability.md`.

## 2026-12-22: Tool source links
- Linked the pinned τ²-bench retail tool implementation, local tool catalog, and policy index
  from the [README](../README.md#3-tool-definitions-17-tools-4-4-7-2). No runtime changes.

## 2026-12-23: Phoenix startup fix
- `observability-start` failed with `ImportError: cannot import name 'LoggingHandler'`:
  Phoenix 21.0.0 imports `opentelemetry.sdk._logs.LoggingHandler`, removed in
  opentelemetry-sdk 1.46.0, and `uvx` resolved the latest SDK.
- `tasks.ps1` and `Makefile` now start Phoenix with `--with "opentelemetry-sdk<1.46"`.
  Phoenix declares no upper bound on the SDK. The project's own SDK pin (1.45.2 in
  `uv.lock`) is unaffected.

## 2026-12-23: Full payloads in Phoenix traces
- When `TRACING_ENABLED=true`, every span now carries OpenInference `input.value` /
  `input.mime_type` / `output.value` / `output.mime_type` with no extra flag:
  - `tau2.turn`: user message and reply.
  - `agent.*`: brief and decision/report.
  - `llm.*`: system prompt plus input items, and model output items.
  - `tool.*`: raw arguments and the returned result or `ToolRegistry.admit` refusal.
  - `policy.search`: query and matches.
- Helpers `input_payload` / `output_payload` in `observability/tracing.py`. Payload
  attributes bypass the 128-char label cap and are bounded at `MAX_PAYLOAD_LENGTH`
  (131,072 chars). The SDK span attribute length limit was raised to match.
- This reverses the old "no message text / arguments / IDs" telemetry rule. Updated
  `docs/architecture.md` §2.6 and §9, `docs/observability.md` (new Payloads section) and
  `.github/copilot-instructions.md`. Secrets, OTLP headers and exception messages are still
  never exported.
- Tests: new `tests/unit/observability/test_model_hooks.py`; orchestrator tests assert turn,
  agent, tool (including a blocked call) payloads; the cap test covers payload truncation.
- Gap: payloads go to whatever OTLP endpoint is configured, not only local Phoenix.

## 2026-12-23: README rewrite
- `README.md` is now an end-to-end guide:
  - Overview and problem statement.
  - τ² retail dataset (`db.json`, `policy.md`, `tasks.json`, splits, multilingual packs) and
    how τ² grades an episode.
  - The 17 tools (4-4-7-2) with inputs, mutation flag and pre-ID usability.
  - Architecture diagram, half-duplex loop, guards, dual-lock confirmation and budgets.
  - Phoenix tracing and payloads, setup, offline checks, smoke runs, the full benchmark
    (Pass^k), and the repository layout.
- Verified against tau2 v2.0.0 source:
  - CLI flags (`--task-ids` with `nargs="+"`, `--save-to` saves to
    `data/simulations/<name>/results.json` and resumes, `--num-trials`, `--task-split-name`
    default `base`).
  - The DB hash is SHA-256 of `json.dumps(sort_keys=True)`.
  - `pass_hat_k`.
  - The item-modification status string `pending (item modified)`.
- Grading note: retail `reward_basis` is `[DB, NL_ASSERTION]` (112 tasks) or `[DB]` (2), so
  `communicate_info` and `action_checks` are diagnostics only in v2.0.0.
- Docs only; no runtime changes.

## 2026-12-23: Tracing on by default for local tau2 runs

- `.env.example` sets `TRACING_ENABLED=true`, with a comment explaining the behavior.
  Every local `make tau2-run` / `python -m support_ops.tau2 run` writes `results.json` and
  streams traces to Phoenix at `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`
  (`http://127.0.0.1:6006/v1/traces`).
- `Settings.tracing_enabled` stays `False`, and only the CLI `run` path opens a tracing
  session. Unit tests use `Settings(_env_file=None)` and clear the tracing variables, and CI
  pins `TRACING_ENABLED: "false"`, so `make check` makes no OTLP exports.
- README section 5 / 6.3, `docs/observability.md`, `docs/architecture.md` section 9, and the
  `Makefile` / `tasks.ps1` hints no longer tell users to pass `TRACING_ENABLED=true` on the
  command line.
