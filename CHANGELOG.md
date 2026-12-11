# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and versions follow
semantic versioning.

## [1.0.0] - 2026-12-11

First stable release. No behaviour change from 0.4.0 — this release
declares the 1.x surface stable:

### Stable surface

- **Python API** — `TokenBudgetGuard` with reserve → settle / release
  semantics, `choose_model_for_call` soft-cap downgrade, `BudgetPolicy`
  / `BudgetScope` / `BudgetStatus`, and the `BudgetExceededError` /
  `ModelNotAllowedError` / `UnknownReservationError` errors.
- **Storage protocol and snapshot format** — the small storage
  protocol, the four Python backends (in-memory, SQLite, Postgres,
  Redis), and the snapshot JSON field names, which the TypeScript
  port writes identically, will not change incompatibly in 1.x.
- **One-call helper and middleware** — `run_guarded_model_call`, the
  WSGI and ASGI middleware classes, `budget_scope_from_headers`, and
  the `ACTUAL_USAGE_REPORT_KEY` environ/scope entry.
- **TypeScript core** — `TokenBudgetGuard`, `runGuardedModelCall`,
  and the in-memory, file, and key-value-client backends in
  `typescript/`, with the same semantics and snapshot format.

### Known limitations (unchanged from 0.4.x)

- The default token estimator is approximate; settling with
  provider-reported usage is exact, only the pre-call hold is
  estimated.
- A scope is updated by load-modify-save under a per-process lock; the
  shared backends are not a distributed lock across processes.
- The WSGI/ASGI middleware and the SQLite/Postgres backends remain
  Python-only; the TypeScript package is not published to npm yet.
- PyPI publication is still blocked on the pending trusted publisher
  for this project on pypi.org; installing from the GitHub repository
  works today.

## [0.4.0] - 2026-12-11

TypeScript port of the core library, in `typescript/`.

### Added

- TypeScript `TokenBudgetGuard` with the Python package's exact
  semantics: `BudgetPolicy` / `BudgetScope` validation, reserve →
  settle / release, model allowlists, the server-set per-call output
  cap, soft-cap downgrade via `chooseModelForCall`, and budget-period
  rollover. Snapshot serialization uses the same JSON field names the
  Python package writes.
- TypeScript storage backends behind the same small interface:
  `InMemoryBudgetStorage`, `FileBudgetStorage` (one JSON file,
  rewritten atomically), and `KeyValueBudgetStorage` (any synchronous
  get/set client the application supplies — no store driver imported).
- Async `runGuardedModelCall`: choose-with-downgrade → reserve → call
  → settle in one helper, releasing on failure and settling with the
  provider-reported `usage.total_tokens` or, when unreported, at the
  full reserved amount. (Async because TypeScript model clients are
  promise-based; the reservation is still taken synchronously first.)
- Runnable TypeScript demo reproducing the Python demo's numbers
  exactly (settle 420 + 400, downgrade at the soft cap, settle 150,
  next call refused at the hard cap), a TypeScript README, and a CI
  job running the TypeScript suite (18 tests) on every push.

### Notes

- The WSGI/ASGI middleware and the SQLite/Postgres backends remain
  Python-only in this version; the TypeScript package is not published
  to npm yet.
- No Python behaviour changed in this release.

## [0.3.0] - 2026-12-11

Shared storage backends: Postgres and Redis.

### Added

- `RedisBudgetStorage` — keeps usage in Redis, shared across every
  process using that Redis. It accepts any client with the
  `redis.Redis` `get`/`set` shape (bytes or string values) and a
  configurable key prefix; this package does not import `redis` itself.
- `PostgresBudgetStorage` — keeps usage in a Postgres table, created on
  first use. It accepts a connection factory returning a DB-API-style
  connection with `%s` placeholders (the `psycopg` / `psycopg2` shape);
  this package imports no Postgres driver itself. Table name is
  validated and configurable.
- Runnable shared-storage demo (`examples/demo_shared_storage.py`):
  two separate guard instances settle against one Redis-backed budget
  and each sees the other's usage (in-process Redis stand-in, so the
  demo runs with no server).

### Notes

- Both backends are covered by tests using fake clients/connections
  with the real interfaces' shapes — no live Redis or Postgres server
  is needed to run the suite, and no live-server integration test is
  claimed.
- Honest limit, documented in the README and the backend docstrings:
  the guard's load-modify-save update is serialised inside one process
  by the storage lock, not by a distributed lock across processes.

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
