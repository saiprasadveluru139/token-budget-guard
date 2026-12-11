# token-budget-guard

Per-user token budgets for LLM features, enforced **inside your own application** — no gateway, no proxy, no new infrastructure to run.

A request-rate limit does not stop a cost problem: a handful of requests with very long prompts can burn through a month of budget in an afternoon. Provider-side caps are organization-wide, so one runaway feature stops everyone. `token-budget-guard` is the small library in between: you wrap your model calls, and each user / feature / tenant gets its own budget, checked **before** the call is made.

## Install

```bash
pip install token-budget-guard
```

Not on PyPI yet — install from GitHub for now:

```bash
pip install git+https://github.com/saiprasadveluru139/token-budget-guard
```

## Quickstart

```python
from token_budget_guard import BudgetPolicy, BudgetScope, TokenBudgetGuard

guard = TokenBudgetGuard(BudgetPolicy(
    token_budget_for_the_period=100_000,   # per period, per scope
    budget_period_in_seconds=86_400,       # a daily budget
    maximum_output_tokens_per_call=1_000,  # server-set cap on max_tokens
))

scope = BudgetScope(user_identifier="user-42", feature_name="summarize")

# 1. Reserve BEFORE the call — raises BudgetExceededError if it would
#    push this user past the cap, so the model is never called.
reservation = guard.reserve_for_prompt_text(
    scope, "your-model-name", prompt_text, maximum_output_tokens=1_000,
)

try:
    response = call_your_model(...)  # your existing provider call
except Exception:
    guard.release(reservation)       # nothing was used; free the hold
    raise

# 2. Settle AFTER the call with the usage the provider reported.
guard.settle(reservation, actual_total_token_count=response.usage.total_tokens)
```

Reserving first is what makes the budget hold under concurrency: simultaneous calls each see the others' reservations, so ten parallel requests cannot all slip under the cap at once.

For the common one-prompt-in, one-response-out call, `run_guarded_model_call` does all four steps (choose the model with soft-cap downgrade, reserve, call, settle or release on failure) in one helper:

```python
from token_budget_guard import run_guarded_model_call

result = run_guarded_model_call(
    guard, scope,
    requested_model_name="your-model-name",
    prompt_text=prompt_text,
    maximum_output_tokens=1_000,
    model_call_function=call_your_model,  # called with model_name=..., maximum_output_tokens=...
)
answer = result.model_response
```

The helper settles with the usage the provider reported when the response carries one (`usage.total_tokens`, attribute or JSON shape); when no usage can be read it settles at the full reserved amount, so an unreported call is never free.

## What it does

- **Per-scope budgets** — a scope is any combination of user, feature, and tenant; each gets its own counter and its own period.
- **Reserve → settle** — the estimated cost (prompt estimate + the output tokens you are about to allow) is held before the call and replaced by the actual reported usage after it; failed calls release the hold in full.
- **Model allowlists** — a policy can restrict which models its budget may be spent on; anything else is refused before the call.
- **Soft-cap downgrade** — past a configurable fraction of the budget (default 80%), `choose_model_for_call` returns a cheaper configured model instead of the requested one; at the hard cap it refuses.
- **Server-set `max_tokens` cap** — the policy caps the output tokens any single call may request, whatever the caller asks for.
- **Storage backends** — in-memory (tests, single process), SQLite (durable, single host), Postgres (durable, shared across processes), and Redis (shared, low-latency) ship in the box, all behind one small protocol. The Postgres and Redis backends take the client or connection your application already has, so this package adds no database driver dependency.
- **Pluggable token counting** — the built-in estimator is a documented heuristic (about four characters per token); pass your provider's real tokenizer as the counting function when you need exact pre-call counts.
- **One-call helper** — `run_guarded_model_call` wraps choose/reserve/call/settle for a single model call, releasing the reservation automatically when the call raises.
- **Framework middleware** — WSGI and ASGI middleware classes put a whole HTTP endpoint under the guard (see below); both are standard-library only, so no framework dependency is added.

## Framework middleware

When the token spend happens inside an HTTP endpoint, wrap the application instead of the call. The middleware identifies the budget scope from the request headers, reserves the estimated request-body tokens plus a configured output allowance before the handler runs, and settles afterwards. Over budget, the handler is never called and the client gets a `429` with a JSON explanation.

```python
from token_budget_guard import (
    BudgetPolicy, TokenBudgetGuard, WsgiBudgetMiddleware, budget_scope_from_headers,
)

guard = TokenBudgetGuard(BudgetPolicy(token_budget_for_the_period=100_000))
application = WsgiBudgetMiddleware(
    your_wsgi_application,          # Django, Flask, or any WSGI app
    guard,
    scope_extractor=lambda headers: budget_scope_from_headers(headers, feature_name="chat"),
    requested_model_name="your-model-name",
    maximum_output_tokens_per_request=1_000,
)
```

`AsgiBudgetMiddleware` takes the same arguments and wraps any ASGI application (FastAPI, Starlette, or a bare ASGI callable); non-HTTP scopes pass straight through. The scope extractor receives the headers as a mapping with lower-cased names; `budget_scope_from_headers` reads `x-user-id` / `x-tenant-id`, and any callable returning a `BudgetScope` works.

If the handler knows the actual usage, it reports it by setting the `token_budget_guard.actual_total_token_count` entry (exported as `ACTUAL_USAGE_REPORT_KEY`) in the WSGI environ or ASGI scope to the provider-reported total; the middleware then settles with that figure instead of the reservation estimate.

## Shared storage: Postgres and Redis

Multi-process deployments need the budget in a shared store. Both backends take the connection or client the application already owns — this package imports neither `psycopg` nor `redis` itself:

```python
import redis
from token_budget_guard import RedisBudgetStorage, TokenBudgetGuard

guard = TokenBudgetGuard(policy, storage_backend=RedisBudgetStorage(redis.Redis(...)))
```

```python
import psycopg
from token_budget_guard import PostgresBudgetStorage, TokenBudgetGuard

guard = TokenBudgetGuard(policy, storage_backend=PostgresBudgetStorage(
    connection_factory=lambda: psycopg.connect(your_connection_string),
))
```

The Redis backend stores one key per scope under a configurable prefix (`key_prefix=`, default `token-budget-guard:`). The Postgres backend creates its table on first use (configurable with `table_name=`).

## Demo

```bash
python examples/demo_budget_guard.py
python examples/demo_middleware.py
python examples/demo_shared_storage.py
```

The first simulates calls against a 1,000-token budget: watch the model downgrade at the soft cap and a later call get refused at the hard cap — with no model ever called for the refused one. The second drives a WSGI endpoint through the middleware: two requests settle at the usage the app reports, and the third is refused with a 429 before the application runs. The third shows two separate guard instances sharing one Redis-backed budget (using an in-process Redis stand-in, so it runs with no server).

## Stability (1.0)

Version 1.0 declares the stable surface: the Python API
(`TokenBudgetGuard` reserve → settle / release, `BudgetPolicy`,
`BudgetScope`), the storage protocol and the snapshot JSON format
(shared byte-for-byte in field names with the TypeScript port),
`run_guarded_model_call`, and the WSGI/ASGI middleware. None of these
will change incompatibly in 1.x. There is no behaviour change from
0.4.0 in this release.

## Honest limitations

- The default token estimator is an estimate. Budgets enforced with it are approximate until you plug in a real tokenizer or settle with provider-reported usage (settling is always exact — only the pre-call hold is estimated).
- The middleware reads the full request body before the handler runs (the reservation needs its token estimate) and replays it to the application; it budgets HTTP requests only — websocket and lifespan scopes pass through untouched.
- The guard updates a scope by loading its snapshot, changing it, and saving it back. The storage lock serialises that sequence inside one process, but it is not a distributed lock across processes — under exact-same-instant contention on one scope from many processes, the shared backends behave as a last-writer-wins store. Budgets remain a strong guardrail, not a transactional ledger.
- The TypeScript port (in `typescript/`) covers the guard, the one-call helper, and the in-memory, file, and key-value-client storage backends; the WSGI/ASGI middleware and the SQLite/Postgres backends are Python-only for now, and the TypeScript package is not on npm yet.
- This is a new project (December 2026). It has no production adoption yet; issues and pull requests are welcome.

## TypeScript

The same library for TypeScript/JavaScript applications lives in
[`typescript/`](typescript/README.md): the same policy, scope, and
reserve → settle semantics, the same snapshot field names on disk, an
async `runGuardedModelCall` (TypeScript model clients are
promise-based), and in-memory, file, and key-value-client (bring your
own synchronous Redis-shaped client) storage backends. Its demo
reproduces the Python demo exactly: settle 420 + 400, downgrade to the
small model at the soft cap, settle 150, and the next call refused at
the hard cap before any model call.

## Development

```bash
pip install -e ".[dev]"
pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

MIT — see [LICENSE](LICENSE).
