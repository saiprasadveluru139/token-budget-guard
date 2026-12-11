# Contributing

Thanks for considering a contribution.

## Setup

```bash
pip install -e ".[dev]"
pytest
```

All tests must pass before a change is merged. New behaviour needs new
tests, and names in the code are full descriptive words — no abbreviations
a new reader would need a glossary for.

## What is most useful right now

- Storage backends for Postgres and Redis implementing the
  `BudgetStorageBackend` protocol.
- Wrappers for common web frameworks that apply a guard around a handler.
- Reports of budgets misbehaving under real concurrency, with a small
  reproduction.

## Pull requests

Keep each pull request to one logical change, describe the behaviour
before and after, and update the CHANGELOG under an "Unreleased" heading
when the change is user-visible.
