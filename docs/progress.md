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
  from the [README](../README.md#agents). No runtime changes.

## 2026-12-23: Phoenix startup fix
- `observability-start` failed with `ImportError: cannot import name 'LoggingHandler'`:
  Phoenix 21.0.0 imports `opentelemetry.sdk._logs.LoggingHandler`, removed in
  opentelemetry-sdk 1.46.0, and `uvx` resolved the latest SDK.
- `tasks.ps1` and `Makefile` now start Phoenix with `--with "opentelemetry-sdk<1.46"`.
  Phoenix declares no upper bound on the SDK. The project's own SDK pin (1.45.2 in
  `uv.lock`) is unaffected.
