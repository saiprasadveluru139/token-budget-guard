# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/), and versions follow
semantic versioning.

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
