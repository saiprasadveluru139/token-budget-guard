"""token-budget-guard: per-user token budgets inside your own application."""

from .budget_guard import (
    BudgetExceededError,
    BudgetReservation,
    BudgetStatus,
    ModelNotAllowedError,
    TokenBudgetGuard,
    UnknownReservationError,
)
from .budget_policy import BudgetPolicy, BudgetScope
from .budget_storage import InMemoryBudgetStorage, SqliteBudgetStorage
from .guarded_model_call import (
    GuardedModelCallResult,
    extract_reported_total_token_count,
    run_guarded_model_call,
)
from .token_counting import estimate_token_count, estimate_token_count_for_messages

__version__ = "0.1.0"

__all__ = [
    "BudgetExceededError",
    "BudgetPolicy",
    "BudgetReservation",
    "BudgetScope",
    "BudgetStatus",
    "GuardedModelCallResult",
    "InMemoryBudgetStorage",
    "ModelNotAllowedError",
    "SqliteBudgetStorage",
    "TokenBudgetGuard",
    "UnknownReservationError",
    "estimate_token_count",
    "estimate_token_count_for_messages",
    "extract_reported_total_token_count",
    "run_guarded_model_call",
]
