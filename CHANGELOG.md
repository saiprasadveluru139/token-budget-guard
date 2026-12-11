# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and versions follow
semantic versioning.

## [0.2.0] - 2026-12-11

Framework wrappers: a one-call helper for direct model calls, and
middleware that puts a whole HTTP endpoint under the guard.

### Added

- `run_guarded_model_call` — choose the model (with soft-cap
  downgrade), reserve, call, and settle in one helper. A call that
  raises releases its reservation and re-raises; a successful call
  settles with the provider-reported usage when the response carries
  one (`usage.total_tokens` in attribute or JSON shape, read by
  `extract_reported_total_token_count` or a caller-supplied extractor),
  and at the full reserved amount when no usage can be read.
  `GuardedModelCallResult` reports the response, the model actually
  used, the settled count, and whether usage was provider-reported.
- `WsgiBudgetMiddleware` and `AsgiBudgetMiddleware` — wrap any WSGI
  application (Django, Flask, bare `wsgiref`) or ASGI application
  (FastAPI, Starlette, bare ASGI callables) with the standard library
  only. The middleware identifies the scope from the request headers
  (`budget_scope_from_headers` covers the common `x-user-id` /
  `x-tenant-id` case), reserves the estimated request-body tokens plus
  a configured output allowance before the handler runs, answers
  `429 Too Many Requests` with a JSON explanation when the reservation
  would pass the hard cap (the handler is never called), settles with
  the actual usage when the application reports it through the
  `ACTUAL_USAGE_REPORT_KEY` environ/scope entry, and releases the
  reservation when the application raises. The ASGI middleware passes
  non-HTTP scopes through untouched and replays the request body it
  read for the reservation to the application.
- Runnable middleware demo (`examples/demo_middleware.py`): two
  requests settle at the usage the application reports, the third is
  refused with a 429.

## [0.1.0] - 2026-12-11

First release: the Python core of the budget guard.

### Added

- `TokenBudgetGuard` with the reserve → settle / release pattern: a
  reservation holds the estimated cost of a call before it is made and is
  replaced by the provider-reported actual usage afterwards, so budgets
  hold under concurrent calls.
- `BudgetScope` (user + feature + tenant, any combination) and
  `BudgetPolicy` (per-period token budget with optional period length,
  soft-cap fraction, model allowlist, downgrade model, and a server-set
  per-call maximum output token cap).
- `BudgetExceededError` when a reservation would pass the hard cap,
  `ModelNotAllowedError` for models outside the allowlist, and
  `UnknownReservationError` for settling or releasing a reservation that
  does not exist.
- Soft-cap model downgrade through `choose_model_for_call`.
- Storage backends: `InMemoryBudgetStorage` and `SqliteBudgetStorage`
  (durable, reservations survive a restart), behind a small protocol an
  application can implement for other stores.
- Token counting: a documented deterministic estimator for raw text and
  chat-style message lists, replaceable with a real tokenizer function.
- Runnable demo (`examples/demo_budget_guard.py`) showing the downgrade at
  the soft cap and a refusal at the hard cap.
