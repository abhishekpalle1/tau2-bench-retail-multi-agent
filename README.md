# multi-agent-customer-support

A five-agent customer-support system that runs natively on
[τ²-bench](https://github.com/sierra-research/tau2-bench)'s **retail** domain: a deterministic
Python orchestrator coordinates a Supervisor and four specialists (OpenAI Agents SDK over
Google Gemini) through one governed `ToolRegistry`, with code-enforced identity, ownership,
confirmation and budget gates, and privacy-safe OpenTelemetry tracing.

See [docs/architecture.md](docs/architecture.md) for the design and
[docs/progress.md](docs/progress.md) for the change log.

## Agents

| Agent | Tools |
|---|---|
| Supervisor | none — returns `SupervisorDecision` (routing, brief, reply, confirmation flag) |
| Customer & Order | `find_user_id_by_email`, `find_user_id_by_name_zip`, `get_user_details`, `get_order_details` |
| Catalog & Pricing | `list_all_product_types`, `get_product_details`, `get_item_details`, `calculate` |
| Order Fulfillment | `cancel_pending_order`, `modify_pending_order_items`, `modify_pending_order_address`, `modify_pending_order_payment`, `exchange_delivered_order_items`, `return_delivered_order_items`, `modify_user_address` |
| Policy & Escalation | `search_policy` (local index of `policy.md`), `transfer_to_human_agents` |

**Where to read the tool code:** The 16 retail tools are implemented in
[`RetailTools` in τ²-bench v2.0.0](https://github.com/sierra-research/tau2-bench/blob/v2.0.0/src/tau2/domains/retail/tools.py).
This repo's [tool catalog](src/support_ops/tools/catalog.py) shows which tools each agent
can call. The one local tool, `search_policy`, uses the
[policy index](src/support_ops/tau2/policy_index.py).

## Setup

1. `uv sync`
2. Create a local environment file from the `.env.example` template and fill in the Gemini
   credential, the agent model and the user-simulator model it lists.

## Checks

```powershell
.\tasks.ps1 check     # ruff, ruff format --check, mypy --strict, pytest (no network, no LLM)
```

`make check` does the same on Linux/macOS.

## Run on τ²-bench retail

```powershell
uv run python -m support_ops.tau2 run --domain retail --user-llm gemini/gemini-2.5-flash `
  --num-tasks 5 --max-concurrency 1
# or
.\tasks.ps1 tau2-run --num-tasks 5 --max-concurrency 1
```

The launcher registers the `support_ops` agent with τ²'s registry and delegates to τ²'s CLI.
The agent model comes from `AGENT_MODEL`; the user simulator model from `--user-llm` or
`USER_SIM_MODEL` (LiteLLM naming, e.g. `gemini/gemini-2.5-flash`, which uses the same Gemini
credential).

## Data

`data/tau2/domains/retail/` contains the τ²-bench v2.0.0 retail database, tasks, splits and
policy (MIT License, © Sierra Research; see `data/tau2/NOTICE`).