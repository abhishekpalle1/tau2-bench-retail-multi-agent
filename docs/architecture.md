# Architecture: support_ops on τ²-bench retail

Source of truth for the repository. If a request conflicts with this document, stop and ask.

## 1. Purpose and scope

`support_ops` is a five-agent customer-support system that runs **natively on τ²-bench's
retail domain** (`sierra-research/tau2-bench`, pinned at `v2.0.0`). τ²-bench owns the
customer database (`RetailDB`), the 16 retail tools (`RetailTools`), the domain policy
(`policy.md`), the user simulator, and the scorer. This repository owns the agent: a
deterministic Python orchestrator that coordinates one Supervisor and four domain
specialists built with the OpenAI Agents SDK over Google Gemini, governed by one
`ToolRegistry` and instrumented with OpenTelemetry.

Out of scope: the former synthetic PostgreSQL/pgvector database, fake payment/shipping
providers, RAG ingestion, the HTTP API/UI, and the former custom benchmark harness. They were
removed; τ²-bench is the benchmark and the database.

## 2. Core principles (non-negotiable)

1. **Agents reason; deterministic Python orchestrates and gates.** Routing limits, tool
   admission, identity, ownership, confirmation, budgets and escalation state live in code.
2. **τ²-bench executes every retail tool.** The agent never holds a private `RetailDB`.
   Every retail tool call is emitted as a τ² `ToolCall` and executed by τ²'s `Environment`,
   which is the database that is scored.
3. **One governed `ToolRegistry`.** Every tool call from every agent passes
   `ToolRegistry.admit` (allowlist → strict Pydantic validation → budget → deterministic
   guards → confirmation gate) and `ToolRegistry.complete` (state capture, ownership
   post-check, span close). Nothing bypasses it.
4. **LLM prompts are never the only safety control.** Identity verification and
   irreversible-mutation confirmation are enforced in code even if a prompt is ignored.
5. **Provider clients only in `src/support_ops/agents/model_provider.py`.** Gemini via its
   OpenAI-compatible endpoint; model IDs come from configuration (`AGENT_MODEL`).
6. **Telemetry is derived, optional and non-authoritative.** When tracing is enabled, spans
   carry the full synthetic τ² retail payloads (messages, prompts, model output, tool
   arguments and results) as OpenInference `input.value` / `output.value` for debugging and
   error analysis. Secrets, OTLP headers and exception messages are never exported.

## 3. Runtime topology

```
tau2 run (half-duplex Orchestrator, UserSimulator, Environment[RetailDB, RetailTools])
        │  UserMessage / ToolMessage                      ▲ AssistantMessage (text XOR 1 tool call)
        ▼                                                 │
SupportOpsAgent (tau2 HalfDuplexAgent adapter, private asyncio loop thread)
        │
        ▼
SupportOrchestrator  ── per user turn: ≤ 6 Supervisor steps ──────────────────────────┐
   │   Supervisor (no tools) → SupervisorDecision{next_step, task_brief,               │
   │                                              message_to_user, user_confirmed_action}
   │   next_step ∈ {customer_order, catalog_pricing, order_fulfillment,               │
   │                policy_escalation, respond_to_user}                               │
   ▼                                                                                  │
Specialist activation (≤ 4 tool calls) ── ToolRegistry.admit/complete ── EnvGateway ──┘
                                                    │                       │
                                      local: search_policy           env: τ² ToolCall
```

### 3.1 Agents and tools (4-4-7-2)

| Agent | Side effects | Tools |
|---|---|---|
| Supervisor | none | — (structured `SupervisorDecision` output) |
| Customer & Order | READ | `find_user_id_by_email`, `find_user_id_by_name_zip`, `get_user_details`, `get_order_details` |
| Catalog & Pricing | READ | `list_all_product_types`, `get_product_details`, `get_item_details`, `calculate` |
| Order Fulfillment | MUTATE | `cancel_pending_order`, `modify_pending_order_items`, `modify_pending_order_address`, `modify_pending_order_payment`, `exchange_delivered_order_items`, `return_delivered_order_items`, `modify_user_address` |
| Policy & Escalation | READ / ESCALATE | `search_policy` (local, `policy.md`), `transfer_to_human_agents` |

All 16 `RetailTools` agent tools (τ²-bench v2.0.0 includes `get_item_details`) plus the
local `search_policy` are registered as `ToolSpec`s (17 tools). `search_policy` runs locally
against an in-memory index of `policy.md`; every other tool is executed by τ²'s environment.

### 3.2 Turn loop (deterministic)

For each `UserMessage`:

1. The confirmation gate reads the new user turn (see §5).
2. Up to **6 Supervisor steps**. Each step runs the Supervisor on a code-built brief
   (transcript, specialist reports this turn, episode state, staged action) and obtains a
   `SupervisorDecision`.
3. `respond_to_user` ends the turn with `message_to_user`.
4. Otherwise the named specialist runs once with the `task_brief`, with a **budget of 4
   tool calls**. Its report is appended to the turn's working notes.
5. The turn ends early, in code, when (a) a mutation was staged and needs confirmation →
   the deterministic confirmation summary is sent; (b) `transfer_to_human_agents`
   succeeded → the fixed transfer message is sent and the episode is escalated.
6. If 6 steps pass without a reply, a fixed fallback reply is sent.

After escalation every later turn returns the fixed transfer message without running agents.

### 3.3 One tool call at a time

τ² policy allows at most one tool call per assistant message. Specialists may emit tool
calls through the SDK; env-bound calls are serialized by the `EnvGateway` lock, and each is
returned to τ² as an `AssistantMessage` with exactly one `ToolCall`. The specialist's
coroutine is suspended until the matching `ToolMessage` arrives (pause/resume via an
awaited future), so SDK conversation state never needs to be reconstructed.
`ModelSettings(parallel_tool_calls=False)` is requested; Gemini may ignore it, which the
serialization makes harmless.

## 4. Deterministic guards (`ToolRegistry.admit` / `complete`)

Evaluated in this order; the first failure returns a structured error to the calling
specialist and **no τ² tool call is made**:

| Order | Check | Error code |
|---|---|---|
| 1 | Tool exists and the agent is allowlisted | `permission_denied` |
| 2 | Episode not escalated | `permission_denied` |
| 3 | Strict Pydantic argument validation (`extra="forbid"`, strict types) | `invalid_arguments` |
| 4 | Specialist activation budget (4 calls) | `budget_exhausted` |
| 5 | Before identity verification only `find_user_id_*`, catalog tools, `calculate`, `search_policy`, `transfer_to_human_agents` | `identity_not_verified` |
| 6 | `user_id` arguments equal the verified user | `user_mismatch` |
| 7 | `get_order_details`: when the verified user's order list is known, the order must be in it | `user_mismatch` |
| 8 | Order MUTATEs: the order was inspected via `get_order_details` and owned by the verified user | `order_not_inspected` |
| 9 | `payment_method_id` belongs to the verified user (from `get_user_details` or an owned order's payment history) | `payment_method_unverified` |
| 10 | Confirmation gate (MUTATE only) | `confirmation_required` |

`complete` (after τ² executes the call):

- `find_user_id_*` success captures `verified_user_id`. **Identity is locked**: a later
  lookup returning a different user is withheld from the agent (`identity_locked`).
- `get_user_details` captures the verified user's order IDs and payment-method IDs.
- `get_order_details` records the order snapshot only if `order.user_id` equals the verified
  user; otherwise the result is withheld (`user_mismatch`), so another customer's data never
  reaches an LLM.
- Successful MUTATEs refresh the order snapshot; `transfer_to_human_agents` sets
  `escalated = True`.

## 5. Confirmation gate (both deterministic and Supervisor)

1. When a MUTATE call passes guards 1–9 without an approval, the registry stages a
   `PendingMutation` (tool name + canonical arguments fingerprint) and returns
   `confirmation_required` to the specialist.
2. The orchestrator ends the turn and **code** renders the exact action summary
   (tool, order, items, payment method, address, reason) and asks for an explicit yes/no.
3. The next **new user turn** is parsed by a deterministic affirmative parser
   (`is_affirmative`): clear "yes"-style phrases with no negation/hedging tokens.
   A non-affirmative turn discards the staged action.
4. A MUTATE is admitted only if **all** hold: the staged fingerprint equals the call's
   fingerprint, the summary was presented, the following user turn parsed affirmative, and
   the Supervisor's decision that activated Order Fulfillment had
   `user_confirmed_action = true`. The Supervisor flag can only block, never approve alone.
5. Approval is **single-use**: it is consumed by the admitted call. Every further mutation
   is staged and confirmed separately.

## 6. Policy grounding

`policy.md` (vendored from τ²-bench) is split into sections by Markdown headings. The local
`search_policy(query)` tool ranks sections by token overlap (deterministic, no embeddings,
no network) and returns up to 3 sections verbatim with their heading paths, so the Policy &
Escalation agent can cite exact rules. The full policy is also given to the Supervisor.

## 7. Packages

```
src/support_ops/
  config.py                  Settings (Gemini, models, tracing)
  agents/
    model_provider.py        ONLY place provider clients/models are constructed
    contracts.py             SupervisorDecision, NextStep, SpecialistReport
    instructions.py          Supervisor and specialist instructions
    definitions.py           Agent topology: role → tools, budgets, output types
    runtime.py               AgentRuntime protocol + ToolInvoker
    sdk_runtime.py           OpenAI Agents SDK implementation of AgentRuntime
    tool_adapter.py          SDK FunctionTools that call the ToolInvoker
    orchestrator.py          SupportOrchestrator: deterministic turn loop
  tools/
    spec.py                  ToolSpec, AgentName, SideEffect, ToolExecution
    contracts.py             Strict Pydantic argument models for the 17 tools
    catalog.py               Registry construction (allowlists, side effects)
    errors.py                ToolErrorCode + structured error payloads
    guards.py                Pure deterministic guard functions
    registry.py              ToolRegistry.admit / complete + spans
  tau2/
    data.py                  Vendored data location (TAU2_DATA_DIR default)
    context.py               Tau2RetailContext: tool schemas + EpisodeState
    policy_index.py          In-memory policy.md section index
    confirmation.py          PendingMutation, summaries, affirmative parser, gate
    agent_adapter.py         SupportOpsAgent(HalfDuplexAgent) + factory
    cli.py, __main__.py      python -m support_ops.tau2 run …
  observability/             tracing, attributes, records, model hooks, redaction
data/tau2/domains/retail/    db.json, tasks.json, split_tasks.json, policy.md (MIT, τ²-bench)
```

## 8. Running

- `python -m support_ops.tau2 run --domain retail --user-llm gemini/<model> …` registers
  the `support_ops` agent factory in τ²'s registry and delegates to `tau2.cli.main`
  (`--agent support_ops` is injected when omitted). The agent's model is `AGENT_MODEL`;
  `--agent-llm` is ignored. The user simulator uses LiteLLM via τ²; `--user-llm` (or
  `USER_SIM_MODEL`) is required so no default `gpt-*` model is used.
- `TAU2_DATA_DIR` defaults to the repository `data/` directory; it is set before `tau2` is
  imported.

## 9. Observability

Span tree per episode turn: `tau2.turn` (CHAIN) → `agent.supervisor` / `agent.<specialist>`
(AGENT) → `llm.<agent>` (LLM, via SDK `RunHooks`) and `tool.<name>` (TOOL; the local
`search_policy` adds a `policy.search` RETRIEVER child). Tool spans carry the tool name, call
sequence, agent, side effect, execution (`environment` / `local`), disposition (`executed`,
`denied`, `staged`, `failed`, `withheld`) and the `ToolErrorCode` behind any refusal. Every
span also carries OpenInference `input.value` / `output.value`: the user message and reply on
`tau2.turn`, briefs and decisions/reports on `agent.*`, the prompt and model output on
`llm.*`, raw arguments and the returned result (or deterministic refusal) on `tool.*`, and
the query and matches on `policy.search`. The data is τ²'s synthetic retail dataset. Never
exported: API keys, OTLP header values, exception messages and stack traces. The code default
is `TRACING_ENABLED=false` (tests and CI export nothing); the `.env.example` template enables it
for local τ² runs; see [observability.md](observability.md).

## 10. Testing

- **Unit** (`tests/unit`, no network/LLM): allowlists, guards, confirmation gate and parser,
  policy index, registry, orchestrator with a scripted runtime, adapter message protocol,
  observability.
- **Offline integration** (`tests/integration`, no network/LLM): scripted Supervisor and
  specialists plus scripted user turns run through `SupportOpsAgent` against a real τ²
  retail `Environment` for task 0 (exchange) and task 69 (cancel). The final
  `env.get_db_hash()` must equal a reference environment replayed from the task's
  `evaluation_criteria.actions`.
- **Live** Gemini tests are marked `@pytest.mark.live_llm`, opt-in via `RUN_LIVE_LLM=1`,
  and excluded from PR CI.

## 11. Engineering conventions

Python 3.12, uv, Pydantic v2, OpenAI Agents SDK, OpenTelemetry. Full type hints; `ruff` and
`mypy --strict` on `src/` (τ²-bench ships no type hints: `tau2.*` is configured with
`ignore_missing_imports` and the adapter module may subclass `Any`). No Docker locally;
no database server is required. Secrets only from environment variables.