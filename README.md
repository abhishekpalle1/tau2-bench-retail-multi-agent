# tau2-bench-retail-multi-agent

`support_ops` is a **five-agent, hub-and-spoke customer-support system** (OpenAI Agents SDK over
Google Gemini). It runs as a native `HalfDuplexAgent` on
[τ²-bench](https://github.com/sierra-research/tau2-bench) **v2.0.0**'s **retail** domain.
A deterministic Python orchestrator routes work between a Supervisor and four specialists. A
single governed `ToolRegistry` gates every tool call in code. Each turn can be traced end to end
with OpenTelemetry + OpenInference in a local **Arize Phoenix**.

> **Design principle:** agents reason; deterministic Python orchestrates, gates and routes.

| Topic | Detailed reference |
|---|---|
| Design (source of truth) | [docs/architecture.md](docs/architecture.md) |
| Tracing and Phoenix | [docs/observability.md](docs/observability.md) |
| Change log | [docs/progress.md](docs/progress.md) |

## Contents

1. [Project overview and problem statement](#1-project-overview-and-problem-statement)
2. [The tau2-bench retail dataset](#2-the-tau2-bench-retail-dataset)
3. [Tool definitions (17 tools, 4-4-7-2)](#3-tool-definitions-17-tools-4-4-7-2)
4. [Multi-agent architecture and deterministic guards](#4-multi-agent-architecture-and-deterministic-guards)
5. [Observability with Arize Phoenix](#5-observability-with-arize-phoenix)
6. [Setup, verification and running evaluations](#6-setup-verification-and-running-evaluations)
7. [Repository layout](#7-repository-layout)

---

## 1. Project overview and problem statement

**What it is.** τ²-bench retail simulates an online store's support desk. An LLM **user
simulator** plays a customer with a scripted goal, such as exchanging a keyboard, cancelling an
order or changing an address. The agent under test must:
- authenticate the customer;
- look up orders and products;
- follow the store policy;
- get explicit confirmation before changing anything;
- leave the store database in exactly the state the task's reference solution produces.

**The problem.** A single prompted agent tends to fail in a few predictable ways:
- It skips confirmation, or treats a vague "sounds good" as consent.
- It acts on an order or payment method that belongs to someone else.
- It mutates an order it never inspected.
- It makes parallel tool calls, or loops without replying.

Rules in a prompt are only suggestions to the model.

**The approach.** This repository:

- splits the work across **five agents**: a tool-less **Supervisor** that routes, plus four
  specialists, each with a strict tool allowlist;
- runs the turn loop, budgets, routing, identity, ownership and confirmation in
  **deterministic Python** (`ToolRegistry.admit`/`complete`, `tools/guards.py`,
  `tau2/confirmation.py`). A model mistake is refused before it can reach τ²'s database;
- plugs into τ²-bench as `SupportOpsAgent(HalfDuplexAgent)`, registered as `support_ops`. τ²
  keeps ownership of the retail database, tools, policy, user simulator and scoring. The agent
  never keeps a private copy of the database;
- optionally traces every turn, agent step, model call and tool call (with full inputs and
  outputs) to a local Arize Phoenix.

| Component | Choice |
|---|---|
| Benchmark | τ²-bench `v2.0.0` (pinned git tag), native retail domain |
| Agents | Supervisor + Customer & Order, Catalog & Pricing, Order Fulfillment, Policy & Escalation |
| Agent framework | OpenAI Agents SDK `0.24.0`, Gemini through its OpenAI-compatible endpoint |
| User simulator | τ²'s LLM user simulator (LiteLLM), also on Gemini |
| Safety | Deterministic guards and a confirmation gate in code; the Supervisor's flag can only block |
| Observability | OpenTelemetry `1.45.2` + OpenInference conventions → Arize Phoenix `21.0.0` (optional) |
| Tooling | Python 3.12, uv, Pydantic v2, ruff, `mypy --strict`, pytest |

---

## 2. The tau2-bench retail dataset

The retail data is vendored, unmodified, from τ²-bench v2.0.0 (MIT License, © Sierra Research;
see [data/tau2/NOTICE](data/tau2/NOTICE)). `TAU2_DATA_DIR` defaults to this repository's
`data/` directory, so no download step is needed.

| File | Role at runtime |
|---|---|
| [`data/tau2/domains/retail/db.json`](data/tau2/domains/retail/db.json) | Initial `RetailDB` state, loaded fresh into τ²'s retail `Environment` for every simulation |
| [`data/tau2/domains/retail/policy.md`](data/tau2/domains/retail/policy.md) | Store policy. τ² passes it to the agent as `domain_policy`; the Supervisor gets it in full and `search_policy` indexes it |
| [`data/tau2/domains/retail/tasks.json`](data/tau2/domains/retail/tasks.json) | 114 evaluation scenarios: what the simulated user wants and how the episode is graded |
| [`data/tau2/domains/retail/split_tasks.json`](data/tau2/domains/retail/split_tasks.json) | Task splits: `base` (all 114), `train` (74), `test` (40) |
| `data/tau2/multilingual/` | τ²'s language packs. τ² v2.0.0 loads them from `$TAU2_DATA_DIR/tau2/multilingual` on every run (these runs use `en`), so they are vendored too. No setup is needed |

### 2.1 `db.json`: the `RetailDB`

The database is held in memory by τ²'s `Environment` and holds **500 `users`**, **50
`products`** and **1,000 `orders`**.

- **Products vs. items.** A **`product_id`** identifies a *product family*, for example
  `1656367028` = "Mechanical Keyboard". Each product has `variants` keyed by **`item_id`**: one
  concrete SKU with its own `options`, `price` and `available` stock flag. For example,
  `7706410293` is the keyboard with `{"switch type": "clicky", "backlight": "none", "size":
  "full size"}` at `269.16`. Exchanges and item modifications must stay within the **same
  `product_id`** and switch to a different, available `item_id`.
- **Users** (`user_id` such as `yusuf_rossi_9620`) have:
  - a `name`, `address` and `email`;
  - their `orders`;
  - `payment_methods` keyed by ID: `credit_card_*` (239), `gift_card_*` (234, with a
    `balance`) and `paypal_*` (222).
- **Orders** (`order_id` such as `#W2378156`) have:
  - a `user_id`, a shipping `address` and a `status`;
  - `items` (each with `name`, `product_id`, `item_id`, `price` and `options`);
  - `fulfillments` (tracking IDs and item IDs);
  - a `payment_history` of `{transaction_type, amount, payment_method_id}` records.
- **Order lifecycle.** The initial statuses are `pending` (423), `processed` (102),
  `delivered` (373) and `cancelled` (102). The mutation tools move orders to `cancelled`,
  `pending (item modified)`, `return requested` or `exchange requested`.

### 2.2 `policy.md`: store rules

The policy is the contract the agent is graded against. The key rules:

| Area | Rule |
|---|---|
| Authentication | Identify the user by **email**, or by **first name + last name + zip**, before anything account-specific, even if they give a user ID. Help only one user per conversation |
| Confirmation | Before any database update (cancel, modify, return, exchange), list the action details and get an explicit **"yes"** |
| Protocol | At most **one tool call at a time**, and never a tool call and a user reply in the same message |
| Actionable orders | Only `pending` or `delivered` orders can be changed. A `processed` order has no action path |
| Cancel | `pending` only. Reason must be exactly `"no longer needed"` or `"ordered by mistake"`. Gift-card refunds are immediate; other methods take 5–7 business days |
| Modify payment | `pending` only. Switch to a single *different* method; a gift card must cover the total |
| Modify items | `pending` only, and **callable once per order**: collect every item first. Same `product_id`, different option. Needs a payment method for the price difference. The status becomes `pending (item modified)`, and the order can no longer be modified or cancelled |
| Return | `delivered` only. Refund to the original payment method or an existing gift card. The status becomes `return requested` |
| Exchange | `delivered` only, **callable once per order**. Same `product_id`, different option. Needs a payment method for the difference (a gift card must have enough balance). The status becomes `exchange requested` |
| Escalation | Transfer to a human **if and only if** the request is outside the agent's actions: call `transfer_to_human_agents`, then send `YOU ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD ON.` |

### 2.3 `tasks.json`: 114 evaluation scenarios

Each task pairs a **`user_scenario`**, which drives τ²'s LLM user simulator, with
**`evaluation_criteria`**, which decides the score. Task 0, abridged:

```json
{
  "id": "0",
  "user_scenario": {
    "instructions": {
      "task_instructions": "You are detail-oriented and want to make sure everything is addressed in one go.",
      "reason_for_call": "You received your order #W2378156 and wish to exchange the mechanical keyboard for the same one but with clicky switches and the smart thermostat for one compatible with Google Home instead of Apple HomeKit. ...",
      "known_info": "You are Yusuf Rossi in zip code 19122.",
      "unknown_info": "You do not remember your email address."
    }
  },
  "evaluation_criteria": {
    "actions": [
      {"name": "find_user_id_by_name_zip", "arguments": {"first_name": "Yusuf", "last_name": "Rossi", "zip": "19122"}},
      {"name": "get_order_details", "arguments": {"order_id": "#W2378156"}},
      {"name": "get_product_details", "arguments": {"product_id": "1656367028"}},
      {"name": "get_product_details", "arguments": {"product_id": "4896585277"}},
      {"name": "exchange_delivered_order_items", "arguments": {
        "order_id": "#W2378156",
        "item_ids": ["1151293680", "4983901480"],
        "new_item_ids": ["7706410293", "7747408585"],
        "payment_method_id": "credit_card_9513926"}}
    ],
    "communicate_info": [],
    "nl_assertions": null,
    "reward_basis": ["DB", "NL_ASSERTION"]
  }
}
```

- **`user_scenario.instructions`**:
  - `reason_for_call` is the customer's goal and its fallbacks;
  - `known_info` is what the simulator may reveal;
  - `unknown_info` is what it cannot provide;
  - `task_instructions` sets its behaviour.

  The simulator ends the conversation with `###STOP###` when it believes the goal is met.
- **`evaluation_criteria.actions`**: the ground-truth tool-call sequence (the gold solution).
- **`communicate_info`**: facts the agent should tell the user (36 tasks).
- **`nl_assertions`**: natural-language statements about the conversation, checked by an LLM
  judge (40 tasks).
- **`reward_basis`**: the components that make up the reward. It is `["DB", "NL_ASSERTION"]`
  for 112 tasks and `["DB"]` for 2.

### 2.4 How τ²-bench grades an episode

1. **DB check.** τ² builds a *gold* environment by replaying `evaluation_criteria.actions` on a
   fresh `RetailDB`. It then compares `get_db_hash()` for the gold environment and the agent's
   environment. The hash is SHA-256 of `json.dumps(db, sort_keys=True)`. A match scores `DB =
   1.0`; any difference (a wrong item, a missing or extra mutation, the wrong payment method)
   scores `0.0`.
2. **NL assertions.** An LLM judge scores the transcript against `nl_assertions`. A task
   without assertions scores `1.0` ("No nl_assertions to evaluate").
3. **Reward** is the product of the components listed in `reward_basis`, so each episode
   scores **`0.0` or `1.0`**.
4. **Diagnostics that do not affect the reward in v2.0.0:**
   - `action_checks` compare the executed tool calls with the gold `actions`. The run summary
     reports them as "Partial Action Reward".
   - `communicate_checks` would check `communicate_info`, but `COMMUNICATE` is in no retail
     task's `reward_basis`.

   Both are still written to `results.json`.

**Why the internal routing is invisible to the scorer.** τ² only sees what crosses the
`HalfDuplexAgent` boundary: one `AssistantMessage` per step, containing either text or exactly
one `ToolCall`, plus the final database. None of the following reach τ²:
- the Supervisor's decisions;
- specialist briefs and reports;
- `search_policy` lookups;
- tool calls that a guard refused or staged.

So the multi-agent design can only help or hurt through the tool calls that execute and the
words sent to the user.

---

## 3. Tool definitions (17 tools, 4-4-7-2)

The agent governs **16 τ² `RetailTools`** plus **one local tool**, `search_policy`. Every tool
is a `ToolSpec` with:
- a side effect: `READ`, `MUTATE` or `ESCALATE`;
- an execution mode: `environment` or `local`;
- an owning specialist;
- a strict Pydantic argument model (`extra="forbid"`, `strict=True`). Field names match
  τ²'s signatures exactly.

**Where to read the tool code:** the 16 retail tools are implemented in
[`RetailTools` in τ²-bench v2.0.0](https://github.com/sierra-research/tau2-bench/blob/v2.0.0/src/tau2/domains/retail/tools.py).
This repository's [tool catalog](src/support_ops/tools/catalog.py) shows which tools each agent
can call. The [argument models](src/support_ops/tools/contracts.py) define each tool's inputs.
The one local tool, `search_policy`, uses the [policy index](src/support_ops/tau2/policy_index.py).

"Pre-ID" marks the tools usable before the customer's identity is verified.

### Customer & Order: 4 × READ

| Tool | Inputs | Purpose | Mutates DB | Pre-ID |
|---|---|---|---|---|
| `find_user_id_by_email` | `email` | Find the user ID for an email. Success **verifies and locks** the identity | No | Yes |
| `find_user_id_by_name_zip` | `first_name`, `last_name`, `zip` | Find the user ID for name + zip. Success **verifies and locks** the identity | No | Yes |
| `get_user_details` | `user_id` | Profile, address, payment methods (gift-card balances) and order IDs | No | No |
| `get_order_details` | `order_id` | Status, items, address, fulfillments and payment history. Required before mutating the order | No | No |

### Catalog & Pricing: 4 × READ

| Tool | Inputs | Purpose | Mutates DB | Pre-ID |
|---|---|---|---|---|
| `list_all_product_types` | — | All product names with their `product_id` | No | Yes |
| `get_product_details` | `product_id` | Every variant: `item_id`, `options`, `price`, `available` | No | Yes |
| `get_item_details` | `item_id` | One variant's options, price and availability | No | Yes |
| `calculate` | `expression` | Arithmetic (`+ - * /`, parentheses), for example price differences | No | Yes |

### Order Fulfillment: 7 × MUTATE

Every tool here needs a verified identity and passes the confirmation gate. The six order
tools also require that the order was inspected and is owned by the customer.

| Tool | Inputs | Purpose | Mutates DB | Pre-ID |
|---|---|---|---|---|
| `cancel_pending_order` | `order_id`, `reason` (`"no longer needed"` \| `"ordered by mistake"`) | Cancel a `pending` order and refund it | Yes | No |
| `modify_pending_order_items` | `order_id`, `item_ids`, `new_item_ids`, `payment_method_id` | Swap items of a `pending` order for other variants of the same product (once per order) | Yes | No |
| `modify_pending_order_address` | `order_id`, `address1`, `address2`, `city`, `state`, `country`, `zip` | Change a `pending` order's shipping address | Yes | No |
| `modify_pending_order_payment` | `order_id`, `payment_method_id` | Move a `pending` order to a different payment method | Yes | No |
| `exchange_delivered_order_items` | `order_id`, `item_ids`, `new_item_ids`, `payment_method_id` | Exchange items of a `delivered` order (once per order) | Yes | No |
| `return_delivered_order_items` | `order_id`, `item_ids`, `payment_method_id` | Return items of a `delivered` order | Yes | No |
| `modify_user_address` | `user_id`, `address1`, `address2`, `city`, `state`, `country`, `zip` | Change the user's default address | Yes | No |

### Policy & Escalation: READ + ESCALATE

| Tool | Inputs | Purpose | Mutates DB | Pre-ID |
|---|---|---|---|---|
| `search_policy` | `query` | **Local** (never sent to τ²). Ranks `policy.md` sections by token overlap and returns up to 3 verbatim, with heading paths | No | Yes |
| `transfer_to_human_agents` | `summary` | **ESCALATE**: hand the customer to a human. The episode is then escalated, and every later turn returns the fixed transfer message | No | Yes |

---

## 4. Multi-agent architecture and deterministic guards

### 4.1 Topology

```text
        tau2-bench v2.0.0 owns the data, RetailTools, policy, user simulator and scoring
+------------------------------------+                +------------------------------------+
| User simulator (LiteLLM -> Gemini) |                | Retail Environment                 |
| plays tasks.json user_scenario     |                | 16 RetailTools over RetailDB       |
+------------------------------------+                +------------------------------------+
      UserMessage |  ^ text reply                          one ToolCall ^  | ToolMessage
                  v  |                                                  |  v
+------------------------------------------------------------------------------------------+
| SupportOpsAgent(HalfDuplexAgent)               src/support_ops/tau2/agent_adapter.py     |
| generate_next_message() returns a text reply or exactly one ToolCall, then               |
| resumes the paused specialist when the matching ToolMessage arrives                      |
+------------------------------------------------------------------------------------------+
                                              |
                                              v
+------------------------------------------------------------------------------------------+
| SupportOrchestrator: deterministic turn loop (<= 6 Supervisor steps per user turn)       |
|                                                                                          |
|               +--------------------------------------------------------+                 |
|               | Supervisor Agent (0 tools)                             |                 |
|               | output: SupervisorDecision { next_step, task_brief,    |                 |
|               |          message_to_user, user_confirmed_action }      |                 |
|               +--------------------------------------------------------+                 |
|               task_brief |  ^ SpecialistReport (control always returns here)             |
|                          v  |                                                            |
| +------------------+ +-------------------+ +-------------------+ +---------------------+ |
| | Customer & Order | | Catalog & Pricing | | Order Fulfillment | | Policy & Escalation | |
| | 4 READ           | | 4 READ            | | 7 MUTATE          | | READ + ESCALATE     | |
| +------------------+ +-------------------+ +-------------------+ +---------------------+ |
|                          |  every tool call (<= 4 per specialist activation)             |
|                          v                                                               |
| ToolRegistry.admit -> tau2 executes the ToolCall -> ToolRegistry.complete                |
| (search_policy runs in-process against the policy.md index; never sent to tau2)          |
| guards.py + confirmation.py: identity lock, ownership, inspection, confirmation          |
+------------------------------------------------------------------------------------------+
```

| Agent | Role | Tools | Output |
|---|---|---|---|
| Supervisor | Reads the transcript, episode state, the turn's specialist reports and the full policy. Decides the next step | none | `SupervisorDecision` (`next_step`, `task_brief`, `message_to_user`, `user_confirmed_action`) |
| Customer & Order | Authentication, profile and order lookups | 4 READ | Report to the Supervisor |
| Catalog & Pricing | Products, variants, availability, price arithmetic | 4 READ | Report to the Supervisor |
| Order Fulfillment | Proposes and executes mutations | 7 MUTATE | Report to the Supervisor |
| Policy & Escalation | Cites policy, transfers to a human | `search_policy`, `transfer_to_human_agents` | Report to the Supervisor |

Specialists never talk to the user or to each other. Every activation returns to the
Supervisor, and only the Supervisor (or code) writes the reply. Model clients are built only in
[model_provider.py](src/support_ops/agents/model_provider.py). The whole agent uses
`AGENT_MODEL`; τ²'s `--agent-llm` is recorded in the results metadata only.

### 4.2 The half-duplex turn loop

1. τ² calls `SupportOpsAgent.generate_next_message()` with a `UserMessage`. The adapter starts
   an orchestrator turn on its private asyncio loop thread.
2. The **confirmation gate** reads the new user turn first (see 4.4).
3. The Supervisor runs on a code-built brief and returns a `SupervisorDecision`.
   `respond_to_user` ends the turn. Any other `next_step` activates that specialist once, with
   the `task_brief`.
4. When a specialist calls a τ² tool that passes `ToolRegistry.admit`, the gateway emits the
   call. The specialist's coroutine is **suspended** on an awaited future, and
   `generate_next_message()` returns an `AssistantMessage` with **exactly one `ToolCall`**.
5. τ² executes the call against `RetailDB` and calls `generate_next_message()` again with the
   `ToolMessage`. The adapter resolves the future and `ToolRegistry.complete` updates the
   episode state. The specialist then **resumes** where it paused, so the SDK conversation
   never has to be rebuilt.
6. The specialist's report goes back to the Supervisor, and the loop repeats, for up to **6
   Supervisor steps**. The turn ends with a text `AssistantMessage` in one of these cases:
   - the Supervisor's reply;
   - the **code-rendered** confirmation prompt, when a mutation was staged;
   - the fixed transfer message, after `transfer_to_human_agents`;
   - a fixed fallback reply, after 6 steps without a reply.

`search_policy` runs in-process and never produces a τ² `ToolCall`.

### 4.3 Deterministic guards: `ToolRegistry.admit` and `complete`

Every tool call, including `search_policy`, goes through
[`ToolRegistry`](src/support_ops/tools/registry.py) and the pure functions in
[guards.py](src/support_ops/tools/guards.py). The checks run in this order. The first failure
returns a structured error to the specialist, and **no τ² tool call is made**.

| # | Check | Error code |
|---|---|---|
| 1 | The tool exists and is on the calling agent's allowlist | `permission_denied` |
| 2 | The episode is not escalated | `permission_denied` |
| 3 | Strict Pydantic argument validation | `invalid_arguments` |
| 4 | Specialist budget: **4 tool calls per activation** | `budget_exhausted` |
| 5 | Before identity is verified, only the Pre-ID tools are allowed | `identity_not_verified` |
| 6 | Any `user_id` argument equals the verified user | `user_mismatch` |
| 7 | `get_order_details`: the order is in the verified user's order list, once that list is known | `user_mismatch` |
| 8 | Order mutations: the order was **inspected** with `get_order_details` and belongs to the verified user | `order_not_inspected` |
| 9 | `payment_method_id` belongs to the verified user (from their profile or an owned order's payment history) | `payment_method_unverified` |
| 10 | Confirmation gate (MUTATE only) | `confirmation_required` |

After τ² executes a call, `complete` reads the `ToolMessage`:

- **Identity lock.** The first successful `find_user_id_*` sets `verified_user_id`. A later
  lookup that returns a *different* user is withheld from the agent (`identity_locked`).
- `get_user_details` records the verified user's order IDs and payment-method IDs.
- `get_order_details` records the order snapshot only if `order.user_id` matches the verified
  user. Otherwise the result is withheld (`user_mismatch`), so another customer's data never
  reaches a model.
- A successful mutation refreshes the order snapshot. A successful `transfer_to_human_agents`
  marks the episode escalated.

### 4.4 Dual-lock mutation confirmation

The gate lives in [confirmation.py](src/support_ops/tau2/confirmation.py):

1. A MUTATE call that passes checks 1–9 without an approval is **staged** as a
   `PendingMutation`: the tool plus a canonical fingerprint of its arguments. The specialist
   receives `confirmation_required`.
2. The orchestrator ends the turn. **Code**, not a model, renders the exact action summary
   (tool, order, items, payment method, address, reason) and asks for an explicit yes or no.
3. The **next new user turn** goes through the deterministic `is_affirmative` parser: clear
   "yes"-style phrases pass; negation or hedging fails. A non-affirmative turn discards the
   staged action.
4. The mutation is admitted only if **all** of these hold:
   - the call's fingerprint equals the staged fingerprint;
   - the summary was shown to the user;
   - the following user turn parsed as affirmative;
   - the Supervisor decision that activated Order Fulfillment set
     `user_confirmed_action = true`.

   The Supervisor's flag can **only block**; it never approves on its own.
5. The approval is **single-use** and bound to those exact arguments. Any other or further
   mutation is staged and confirmed separately.

### 4.5 Budgets

| Budget | Limit | Enforced by |
|---|---|---|
| Supervisor steps per user turn | 6, then a fixed fallback reply | `SupportOrchestrator` |
| Tool calls per specialist activation | 4, then `budget_exhausted` | `ToolRegistry.admit` (check 4) |
| τ² tool calls per assistant message | 1, serialized by the gateway lock | `SupportOpsAgent` / `_AdapterGateway` |

---

## 5. Observability with Arize Phoenix

Tracing is **on for local runs**: [.env.example](.env.example) sets `TRACING_ENABLED=true`, so
with that in your `.env`, every `make tau2-run` / `python -m support_ops.tau2 run` writes
τ²'s `results.json` **and** streams traces to Phoenix at the same time. The code default in
`Settings` stays `False`, and pytest/CI never read `.env` values, so `make check` exports
nothing. Tracing is derived and non-authoritative: it never affects a decision, and a tracing
failure never changes a reply or a tool call. The code lives in
[src/support_ops/observability/](src/support_ops/observability/). Each orchestrated user turn
becomes one trace:

```text
tau2.turn                                   CHAIN   (root)
├── agent.supervisor                        AGENT   one per Supervisor step (≤ 6)
│   └── llm.supervisor                      LLM     one per model request
├── agent.customer_order                    AGENT   specialist activation
│   ├── llm.customer_order                  LLM
│   └── tool.get_order_details              TOOL    one per tool call (≤ 4 per activation)
├── agent.policy_escalation                 AGENT
│   └── tool.search_policy                  TOOL
│       └── policy.search                   RETRIEVER  local policy.md index
└── ...
```

Key attributes:

| Span | Attributes |
|---|---|
| `tau2.turn` | `support.turn.outcome` (`replied`, `confirmation_requested`, `escalated`, `fallback`), `support.turn.supervisor_steps`, `support.turn.tool_calls`, `support.identity_verified`, `support.confirmation_pending`, `support.escalated` |
| `agent.*` | `support.agent`, `support.supervisor.next_step`, `support.supervisor.user_confirmed_action`, `support.agent.status`, `support.agent.tool_calls` |
| `llm.*` | `llm.model_name`, `llm.provider` (`google`), `llm.token_count.{prompt,completion,total}` |
| `tool.*` | `tool.name`, `support.tool.side_effect`, `support.tool.execution`, **`support.tool.disposition`** (`executed`, or the not-executed values `denied` / `staged` / `withheld` / `failed`), `support.tool.error_code` |

**Full payloads by default.** Every span carries OpenInference `input.value` /
`input.mime_type` and `output.value` / `output.mime_type`. Phoenix shows them in its
**Input** and **Output** tabs:

| Span | Input | Output |
|---|---|---|
| `tau2.turn` | The user message | The reply sent back to τ² (Supervisor text, confirmation prompt, transfer or fallback) |
| `agent.supervisor` / `agent.<specialist>` | The code-built brief | The `SupervisorDecision` (JSON) or the specialist report |
| `llm.<agent>` | `{"system_prompt", "input"}` as sent to the model (JSON) | The model's output items (JSON) |
| `tool.<name>` | The raw tool arguments (JSON) | τ²'s result, a withheld-result error, or the `ToolRegistry.admit` refusal such as `confirmation_required` |
| `policy.search` | The query | The matching sections |

The data is τ²'s synthetic retail dataset. Payloads are capped at 131,072 characters each and
go to whatever OTLP endpoint is configured (local Phoenix by default). API keys, OTLP header
values, exception messages and stack traces are **never** exported.

### 5.1 Run Phoenix and trace a task

Phoenix `21.0.0` runs through `uvx`, isolated from the project environment, on `127.0.0.1:6006`
only. Both task runners pin `--with "opentelemetry-sdk<1.46"`: Phoenix 21.0.0 imports
`LoggingHandler`, which opentelemetry-sdk 1.46.0 removed.

macOS / Linux:

```bash
# Terminal 1: Phoenix in the foreground (Ctrl+C stops it)
make observability-start

# Terminal 2: check that Phoenix is up, then run one task (PAID: calls Gemini).
# TRACING_ENABLED=true comes from .env; results.json and the Phoenix trace are both written.
make observability-smoke
make tau2-run ARGS="--task-ids 0"
```

Windows PowerShell:

```powershell
.\tasks.ps1 observability-start          # terminal 1
.\tasks.ps1 observability-smoke          # terminal 2
.\tasks.ps1 tau2-run --task-ids 0
```

To skip tracing for a single run, override the file from the shell, for example
`TRACING_ENABLED=false make tau2-run ARGS="--task-ids 0"` (PowerShell:
`$env:TRACING_ENABLED = "false"`).

Open <http://127.0.0.1:6006> and select the `support-ops-local` project (`PHOENIX_PROJECT_NAME`).
In the **Spans** tab, clear the default `parent_id is None` filter, then try these filters:

| Goal | Filter |
|---|---|
| Turns that asked for confirmation | `name == 'tau2.turn' and support.turn.outcome == 'confirmation_requested'` |
| Refused tool calls | `span_kind == 'TOOL' and support.tool.disposition == 'denied'` |
| Confirmation-gate blocks | `support.tool.error_code == 'confirmation_required'` |
| Executed mutations | `support.tool.side_effect == 'MUTATE' and support.tool.disposition == 'executed'` |
| Supervisor fallbacks | `support.turn.outcome == 'fallback'` |

Phoenix stores its data in `~/.local/share/support-ops/phoenix` (Make) or
`%LOCALAPPDATA%\support-ops\phoenix` (PowerShell), outside the repository. If Phoenix is not
running, a traced run still completes; the spans are dropped.

### 5.2 Inspect τ² results

τ² writes each run to `data/simulations/<save_to>/results.json`. Without `--save-to`, the
folder is named `<timestamp>_retail_support_ops_<agent-llm>_user_simulator_<user-llm>_en`. The
file contains:
- `info`: the run configuration;
- `tasks`;
- `simulations[]`.

Each simulation has `task_id`, `trial`, `termination_reason`, the full `messages` transcript
and `reward_info`. The `reward_info` object holds:
- `reward`;
- `reward_basis`;
- `reward_breakdown`;
- `db_check`;
- `action_checks`;
- `nl_assertions`;
- `communicate_checks`.

```bash
uv run python -m support_ops.tau2 view          # τ²'s interactive viewer over data/simulations
jq '.simulations[] | {task_id, trial, reward: .reward_info.reward, breakdown: .reward_info.reward_breakdown}' \
  data/simulations/<run>/results.json
```

To debug a failed task, find the first executed tool call in `action_checks` that differs from
the gold actions. Then open that turn's `tool.*` and `agent.order_fulfillment` spans in Phoenix
to see the exact arguments and the brief that produced them.

---

## 6. Setup, verification and running evaluations

### 6.1 Prerequisites

- Python **3.12** and [uv](https://docs.astral.sh/uv/). τ²-bench is installed from its pinned
  git tag, so `git` must be available.
- A Gemini API key, needed only for paid runs and live tests.
- No Docker and no database server: τ²'s retail environment runs in-process from `data/`.

### 6.2 Install

```bash
make install          # uv sync --locked   (Windows: .\tasks.ps1 install)
make lock             # uv lock: only after changing dependencies in pyproject.toml
```

### 6.3 Configure the environment file

Create a local `.env` from the [.env.example](.env.example) template (`.env` is git-ignored)
and fill in:

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini credential for the agents and τ²'s user simulator (LiteLLM reads it from the environment) |
| `AGENT_MODEL` | Gemini model for the Supervisor and the four specialists, for example `gemini-2.5-flash` |
| `USER_SIM_MODEL` | LiteLLM model name for the user simulator, for example `gemini/gemini-2.5-flash`. `--user-llm` overrides it |
| `GEMINI_OPENAI_BASE_URL` | Gemini's OpenAI-compatible endpoint (already set) |
| `TAU2_DATA_DIR` | Optional. Defaults to this repository's `data/` |
| `TRACING_ENABLED` | `true` in the template: every `tau2-run` writes `results.json` and Phoenix traces together. Set `false` to turn tracing off (section 5) |
| `TRACING_EXPORTER`, `TRACING_SAMPLE_RATIO`, `OTEL_*`, `PHOENIX_PROJECT_NAME`, `GIT_SHA` | Tracing settings; `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` points at local Phoenix, `http://127.0.0.1:6006/v1/traces` (section 5) |

Shell environment variables override the file. No model name is hard-coded, and no default
`gpt-*` model is ever used.

### 6.4 Offline checks (no network, no LLM, $0)

```bash
make check            # Windows: .\tasks.ps1 check
```

`check` runs `ruff check`, `ruff format --check`, `mypy --strict` and `pytest -m "not
live_llm"`:

- **Unit tests** (`tests/unit/`) cover:
  - tool allowlists;
  - every guard and error code;
  - the confirmation gate and the affirmative parser;
  - the policy index;
  - the registry;
  - the orchestrator loop with scripted agents;
  - the adapter's message protocol;
  - the τ² CLI launcher;
  - tracing attributes and payloads.
- **Offline τ² integration tests** (`tests/integration/test_tau2_offline.py`) drive scripted
  agents and users through `SupportOpsAgent` against a **real τ² retail `Environment`**:
  - task **0** (exchange) and task **69** (cancel) must end with `get_db_hash()` equal to a
    reference environment replayed from each task's gold actions;
  - a third test checks that a declined cancel is never executed, even when the Supervisor
    claims consent.

The τ²-dependent tests skip if τ² is not installed. CI
([.github/workflows/ci.yml](.github/workflows/ci.yml)) requires τ² and runs the same `lint`,
`typecheck` and `test` targets on pull requests and pushes to `develop` and `main`.

Live Gemini tests are opt-in and paid: `make test-live` (`RUN_LIVE_LLM=1`, marker `live_llm`).

### 6.5 Smoke runs on τ² retail (PAID: calls Gemini)

`tau2-run` calls `python -m support_ops.tau2 run --domain retail`. The launcher:
- registers the `support_ops` agent and injects `--agent support_ops`;
- fills `--agent-llm` from `AGENT_MODEL` and `--user-llm` from `USER_SIM_MODEL`;
- passes every other flag to τ²'s own CLI.

```bash
# One task
make tau2-run ARGS="--task-ids 0 --save-to smoke-task0"

# A few curated tasks, one at a time
make tau2-run ARGS="--task-ids 0 1 69 --max-concurrency 1 --save-to smoke-curated"

# The first five tasks
make tau2-run ARGS="--num-tasks 5 --max-concurrency 1"
```

```powershell
.\tasks.ps1 tau2-run --task-ids 0 1 69 --max-concurrency 1 --save-to smoke-curated
```

Results land in `data/simulations/<save-to>/results.json`. Re-running with the same
`--save-to` resumes the run instead of starting over.

### 6.6 Full 114-task benchmark (Pass^1 / Pass^k)

Without `--task-ids` or `--num-tasks`, τ² runs every task in the `base` split (all 114).

```bash
# Pass^1 over all 114 tasks
make tau2-run ARGS="--num-trials 1 --max-concurrency 3 --save-to retail-full-k1"

# Pass^1 … Pass^4: every task 4 times
make tau2-run ARGS="--num-trials 4 --max-concurrency 3 --save-to retail-full-k4"

# Only the 40-task held-out test split
make tau2-run ARGS="--task-split-name test --save-to retail-test-k1"
```

**Pass^k** is the chance that *all k* independent trials of a task succeed, averaged over
tasks. τ² computes it from `--num-trials` (n) and each task's success count (c) as
C(c, k) / C(n, k), and prints it in the "Agent Performance Metrics" panel. A full run makes
114 × trials conversations, each with several Supervisor and specialist model calls, so start
with smoke runs and keep `--max-concurrency` within your Gemini rate limits.

---

## 7. Repository layout

```text
.
├── .github/
│   ├── copilot-instructions.md      Repository rules for coding agents
│   └── workflows/ci.yml             Lint, mypy --strict, offline tests (no secrets, no LLM)
├── data/
│   ├── tau2/
│   │   ├── NOTICE                   MIT license for the vendored τ²-bench data
│   │   ├── domains/retail/          db.json, policy.md, tasks.json, split_tasks.json
│   │   └── multilingual/            τ² language packs (en, es, hi, ko, pt, zh)
│   └── simulations/                 τ² run outputs (<run>/results.json)
├── docs/
│   ├── architecture.md              Design: source of truth
│   ├── observability.md             Tracing, spans, payloads, Phoenix
│   └── progress.md                  Change log
├── src/support_ops/
│   ├── config.py                    Settings from environment variables / .env
│   ├── agents/
│   │   ├── model_provider.py        The only place Gemini clients and models are built
│   │   ├── contracts.py             SupervisorDecision, NextStep, SpecialistReport
│   │   ├── instructions.py          Supervisor and specialist instructions
│   │   ├── definitions.py           Topology: role → tools, budgets, output types
│   │   ├── runtime.py               AgentRuntime protocol + ToolInvoker
│   │   ├── sdk_runtime.py           OpenAI Agents SDK implementation of AgentRuntime
│   │   ├── tool_adapter.py          SDK FunctionTools that call the ToolInvoker
│   │   └── orchestrator.py          SupportOrchestrator: deterministic turn loop
│   ├── tools/
│   │   ├── spec.py                  ToolSpec, ToolName, AgentName, SideEffect, ToolExecution
│   │   ├── contracts.py             Strict Pydantic argument models for the 17 tools
│   │   ├── catalog.py               Allowlists (4-4-7-2), side effects, registry construction
│   │   ├── errors.py                ToolErrorCode + structured error payloads
│   │   ├── guards.py                Pure deterministic guard functions
│   │   └── registry.py              ToolRegistry.admit / complete + tool spans
│   ├── tau2/
│   │   ├── agent_adapter.py         SupportOpsAgent(HalfDuplexAgent) + factory registration
│   │   ├── cli.py, __main__.py      python -m support_ops.tau2 run …
│   │   ├── confirmation.py          PendingMutation, summaries, affirmative parser, gate
│   │   ├── context.py               Tau2RetailContext: tool schemas + EpisodeState
│   │   ├── data.py                  TAU2_DATA_DIR default (repository data/)
│   │   └── policy_index.py          In-memory policy.md section index (search_policy)
│   └── observability/
│       ├── tracing.py               Provider setup, span helpers, payload attributes
│       ├── attributes.py            Closed Attr / ResourceAttr enums, span kinds, MIME types
│       ├── model_hooks.py           SDK RunHooks → llm.* spans
│       ├── records.py               Span records for turns, agents and tools
│       └── redaction.py             Label and payload caps, secret-free errors
├── tests/
│   ├── unit/                        benchmark/, observability/, orchestration/, tools/, config
│   ├── integration/
│   │   ├── test_tau2_offline.py     Task 0 / task 69 DB-hash tests against real τ²
│   │   └── test_gemini_smoke.py     live_llm (opt-in, paid)
│   ├── scripted_runtime.py          Scripted Supervisor/specialists for offline tests
│   └── span_capture.py              In-memory span exporter for tracing tests
├── .env.example                     Configuration template
├── Makefile                         macOS/Linux tasks: install, check, tau2-run, observability-*
├── tasks.ps1                        Windows equivalents of the Makefile targets
├── pyproject.toml / uv.lock         Pinned dependencies (τ²-bench from git tag v2.0.0)
└── .python-version                  3.12
```