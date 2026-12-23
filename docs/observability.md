# Observability and agent tracing

Tracing answers one debugging question:

> What happened during this τ²-bench user turn, which agents ran, where was time spent, which
> tools were admitted, refused or executed, and why?

Telemetry is **derived, optional, non-authoritative, safe to lose and privacy-restricted**. The
authoritative records are τ²'s own simulation results (messages, tool calls, final database hash
and reward) plus the in-process `ToolCallRecord`s. No production code reads exported telemetry to
make a decision, and tracing failures never change an agent reply or a tool call.

## Design

| Concern | Choice |
|---|---|
| Instrumentation | Manual, repository-owned spans (`src/support_ops/observability/`) |
| API / SDK | `opentelemetry-api` + `opentelemetry-sdk` |
| Export | OTLP/HTTP protobuf (`opentelemetry-exporter-otlp-proto-http`) or console |
| Conventions | OpenInference span kinds (`openinference.span.kind`) and `llm.*` / `tool.name` keys, written as plain strings; no OpenInference package dependency |
| Model calls | Agents SDK `RunHooks` (`observability/model_hooks.py`) create `llm.<agent>` spans; **Agents SDK tracing stays disabled** |
| Trace UI | Arize Phoenix, local only, run outside the project through `uvx` (never in `pyproject.toml`/`uv.lock`) |
| Provider lifecycle | A private `TracerProvider` owned by `observability/tracing.py`; the global `trace.set_tracer_provider` is never called |
| Session | `python -m support_ops.tau2 run ...` wraps τ²'s CLI in `tracing_session(settings)`, which configures and flushes the provider |

When `TRACING_ENABLED=false` (the default) every span helper is a no-op. Unit and offline tests
run without Phoenix.

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `TRACING_ENABLED` | `false` | Master switch |
| `TRACING_EXPORTER` | `otlp_http` | `otlp_http` or `console` |
| `TRACING_SAMPLE_RATIO` | `1.0` | Parent-based ratio sampler, `0.0`–`1.0` |
| `OTEL_SERVICE_NAME` | `support-ops` | `service.name` resource attribute |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | `http://127.0.0.1:6006/v1/traces` | Plain `http` only for a loopback host; no embedded credentials |
| `OTEL_EXPORTER_OTLP_HEADERS` | unset | `key=value,...`; treated as a secret, never logged or exported |
| `PHOENIX_PROJECT_NAME` | `support-ops-local` | `openinference.project.name` resource attribute (the Phoenix project) |
| `GIT_SHA` | unset | Optional. When missing, tracing still initializes and `support.git_sha` is omitted |

Endpoint, header and `GIT_SHA` validation applies only when tracing is enabled.

## Running Phoenix locally

Phoenix is pinned to **`arize-phoenix==21.0.0`** in one constant per task runner
(`$PhoenixVersion` in `tasks.ps1`, `PHOENIX_VERSION` in the `Makefile`; a unit test keeps them
equal). It runs on Python 3.12 through `uvx`, isolated from the project environment.
Both runners also pass `--with "opentelemetry-sdk<1.46"`: Phoenix 21.0.0 imports
`opentelemetry.sdk._logs.LoggingHandler`, which opentelemetry-sdk 1.46.0 removed, so an
uncapped `uvx` install fails at startup with an `ImportError`.

```powershell
# Terminal 1: Phoenix in the foreground (Ctrl+C stops it)
.\tasks.ps1 observability-start

# Terminal 2: check that the pinned Phoenix answers on 127.0.0.1:6006
.\tasks.ps1 observability-smoke

# Then trace one τ² task (TRACING_ENABLED=true in .env or the shell)
.\tasks.ps1 tau2-run --task-ids 0
```

`observability-start` sets, for the Phoenix process only:

| Variable | Value | Why |
|---|---|---|
| `PHOENIX_WORKING_DIR` | `%LOCALAPPDATA%\support-ops\phoenix` (Makefile: `~/.local/share/support-ops/phoenix`) | Trace data stays outside the repository |
| `PHOENIX_SQL_DATABASE_URL` | `sqlite:///<working dir>/phoenix.db` | Explicit SQLite, so ambient `PHOENIX_POSTGRES_*` variables can never redirect traces |
| `PHOENIX_HOST` / `PHOENIX_PORT` | `127.0.0.1` / `6006` | Loopback only |
| `PHOENIX_ALLOW_EXTERNAL_RESOURCES` | `false` | The UI loads no external assets |
| `PHOENIX_TELEMETRY_ENABLED` | `false` | Phoenix's own product telemetry is off |
| `PHOENIX_DISABLE_AGENT_ASSISTANT` / `PHOENIX_AGENTS_DISABLE_BASH` | `true` / `true` | Trace viewing only (the local server has no authentication) |
| `PHOENIX_ALLOWED_SANDBOX_PROVIDERS` | `NONE` | No code-execution sandboxes |
| `PHOENIX_ENABLE_MCP_SERVER` | `false` | No MCP endpoint |

`observability-smoke` fails fast unless `http://127.0.0.1:6006/arize_phoenix_version` answers
with the pinned version; it does not start a run itself (a τ² run needs Gemini credentials).

If Phoenix is not running, a traced run still completes normally; the OpenTelemetry SDK logs
`Failed to export spans batch ...` and the spans are dropped.

## Span tree

One trace per user turn handled by the orchestrator (τ²'s greeting is not a turn):

```text
tau2.turn                                   CHAIN   (root)
├── agent.supervisor                        AGENT   one per Supervisor step (≤ 6)
│   └── llm.supervisor                      LLM     detached CLIENT span per model request
├── agent.customer_order                    AGENT   specialist activation
│   ├── llm.customer_order                  LLM
│   └── tool.get_order_details              TOOL    one per tool call (≤ 4 per activation)
├── agent.policy_escalation                 AGENT
│   └── tool.search_policy                  TOOL
│       └── policy.search                   RETRIEVER  local policy.md index
└── ...
```

Agent span names use the `AgentName` values (`supervisor`, `customer_order`, `catalog_pricing`,
`order_fulfillment`, `policy_escalation`). Tool span names use the `ToolName` value; a call to an
unknown tool name produces `tool.unknown`, never the model-supplied string.

Events on `tau2.turn`:

| Event | When |
|---|---|
| `support.mutation_staged` | A MUTATE call was staged and the turn returns the code-rendered confirmation prompt |
| `support.fallback_reply` | The Supervisor used all 6 steps without replying; the turn returns the fixed fallback reply |

## Span status

Status describes **operational failure**, not negative business outcomes. Business results are
attributes. Status descriptions are never set.

| Situation | Status | Where the outcome is visible |
|---|---|---|
| Tool refused before execution (permission, invalid arguments, budget, identity, ownership, inspection, payment method) | UNSET | `support.tool.disposition=denied`, `support.tool.error_code` |
| MUTATE call held by the confirmation gate | UNSET | `support.tool.disposition=staged`, `support.tool.error_code=confirmation_required` |
| τ² executed a lookup but a post-check withheld the result (another customer's record, identity locked) | UNSET | `support.tool.disposition=withheld`, `support.tool.error_code` |
| τ² environment executed the call and returned an error | UNSET | `support.tool.disposition=failed`, `support.tool.error_code=tool_failed` |
| Supervisor fallback after 6 steps | UNSET | `support.turn.outcome=fallback`, `support.fallback_reply` event |
| Supervisor step or specialist raised (model error, invalid output) | **ERROR** (`error.type=<exception class>`) on `agent.*` | `support.agent.status=failed` |
| Model request raised or never completed | **ERROR** on `llm.*` (`error.type=<exception class>` or `llm_call_incomplete`) | — |
| Unexpected exception crossing any span | **ERROR** (`error.type=<exception class>`) | — |

`error.type` is always a sanitized exception class name or a closed repository value.

## Attributes

Every exported key is a member of `Attr` / `ResourceAttr` in `observability/attributes.py`.

- **Resource:** `service.name`, `service.version`, `deployment.environment.name`,
  `openinference.project.name`, `support.git_sha` (optional), `support.openai_agents.version`.
- **Turn (`tau2.turn`):** `support.turn.index`, `support.turn.outcome` (`replied`,
  `confirmation_requested`, `escalated`, `fallback`), `support.turn.supervisor_steps`,
  `support.turn.tool_calls`, `support.identity_verified`, `support.confirmation_pending`,
  `support.escalated`.
- **Agents (`agent.*`):** `support.agent`; Supervisor steps add `support.supervisor.next_step`
  and `support.supervisor.user_confirmed_action`; specialists add `support.agent.status`
  (`completed` / `failed`) and `support.agent.tool_calls`.
- **Model calls (`llm.*`):** `support.agent`, `llm.model_name`, `llm.provider` (`google`),
  `support.llm.request_index`, `support.llm.sdk_requests`,
  `llm.token_count.{prompt,completion,total}` (only when reported).
- **Tools (`tool.*`):** `tool.name`, `support.tool.sequence`, `support.agent`,
  `support.tool.side_effect`
  (`READ` / `MUTATE` / `ESCALATE`), `support.tool.execution` (`environment` / `local`),
  `support.tool.disposition` (`executed` / `denied` / `staged` / `failed` / `withheld`),
  `support.tool.error_code`, `support.tool.rejected_arg_fields`
  (schema field names only) and `support.tool.rejected_arg_unknown_count`.
- **Policy retrieval (`policy.search`):** `support.policy.result_count`.

## Privacy

Never exported (span names, attributes, events, status descriptions, resources or telemetry
logs): customer and assistant messages, prompts, instructions, task briefs, model input/output,
policy query text, raw tool arguments and results, user IDs, names, emails, zip codes, addresses,
order IDs, item IDs, payment method IDs, amounts, provider tool-call IDs, the confirmation
summary, exception messages, stack traces, API keys and OTLP header values. Strings are capped at
128 characters and sequences at 10 items; span attribute/event/link limits are bounded.

Sentinel tests (`tests/unit/observability/`, `tests/unit/orchestration/test_orchestrator_loop.py`)
fail if such values appear in exported spans.

## Phoenix queries

Open `http://127.0.0.1:6006`, select the `support-ops-local` project, open the **Spans** tab and
use the span filter box. Phoenix 21.0.0 pre-fills that box with `parent_id is None` (root spans
only); clear it first, otherwise filters on child spans (`tool.*`, `llm.*`) match nothing.
Bare dotted attribute names resolve to the nested attribute path; string literals use single
quotes and booleans are the Python literals `True` / `False`.

| Goal | Filter |
|---|---|
| Turns that asked for confirmation | `name == 'tau2.turn' and support.turn.outcome == 'confirmation_requested'` |
| Turns that hit the Supervisor fallback | `support.turn.outcome == 'fallback'` |
| Escalated turns | `name == 'tau2.turn' and support.escalated == True` |
| Operational errors only | `status_code == 'ERROR'` |
| Refused tool calls | `span_kind == 'TOOL' and support.tool.disposition == 'denied'` |
| Confirmation-gate blocks | `support.tool.error_code == 'confirmation_required'` |
| Executed mutations | `support.tool.side_effect == 'MUTATE' and support.tool.disposition == 'executed'` |
| Slow model calls | `span_kind == 'LLM' and latency_ms > 2000` |
