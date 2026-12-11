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

## What it does

- **Per-scope budgets** — a scope is any combination of user, feature, and tenant; each gets its own counter and its own period.
- **Reserve → settle** — the estimated cost (prompt estimate + the output tokens you are about to allow) is held before the call and replaced by the actual reported usage after it; failed calls release the hold in full.
- **Model allowlists** — a policy can restrict which models its budget may be spent on; anything else is refused before the call.
- **Soft-cap downgrade** — past a configurable fraction of the budget (default 80%), `choose_model_for_call` returns a cheaper configured model instead of the requested one; at the hard cap it refuses.
- **Server-set `max_tokens` cap** — the policy caps the output tokens any single call may request, whatever the caller asks for.
- **Storage backends** — in-memory (tests, single process) and SQLite (durable, single host) ship in the box; the backend is a small protocol, so Postgres/Redis backends can be supplied by the application.
- **Pluggable token counting** — the built-in estimator is a documented heuristic (about four characters per token); pass your provider's real tokenizer as the counting function when you need exact pre-call counts.

## Demo

```bash
python examples/demo_budget_guard.py
```

Simulates calls against a 1,000-token budget: watch the model downgrade at the soft cap and a later call get refused at the hard cap — with no model ever called for the refused one.

## Honest limitations

- The default token estimator is an estimate. Budgets enforced with it are approximate until you plug in a real tokenizer or settle with provider-reported usage (settling is always exact — only the pre-call hold is estimated).
- v0.1 is the Python core. Framework wrappers, Postgres/Redis backends, and a TypeScript port are planned increments, not shipped features.
- This is a new project (December 2026). It has no production adoption yet; issues and pull requests are welcome.

## Development

```bash
pip install -e ".[dev]"
pytest
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

MIT — see [LICENSE](LICENSE).
