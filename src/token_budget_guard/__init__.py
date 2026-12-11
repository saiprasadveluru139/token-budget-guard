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
from .budget_storage import InMemoryBudgetStorage, PostgresBudgetStorage, RedisBudgetStorage, SqliteBudgetStorage
from .guarded_model_call import (
    GuardedModelCallResult,
    extract_reported_total_token_count,
    run_guarded_model_call,
)
from .token_counting import estimate_token_count, estimate_token_count_for_messages
from .web_framework_middleware import (
    ACTUAL_USAGE_REPORT_KEY,
    AsgiBudgetMiddleware,
    WsgiBudgetMiddleware,
    budget_scope_from_headers,
)

__version__ = "0.4.0"

__all__ = [
    "ACTUAL_USAGE_REPORT_KEY",
    "AsgiBudgetMiddleware",
    "BudgetExceededError",
    "BudgetPolicy",
    "BudgetReservation",
    "BudgetScope",
    "BudgetStatus",
    "GuardedModelCallResult",
    "InMemoryBudgetStorage",
    "ModelNotAllowedError",
    "PostgresBudgetStorage",
    "RedisBudgetStorage",
    "SqliteBudgetStorage",
    "TokenBudgetGuard",
    "UnknownReservationError",
    "WsgiBudgetMiddleware",
    "budget_scope_from_headers",
    "estimate_token_count",
    "estimate_token_count_for_messages",
    "extract_reported_total_token_count",
    "run_guarded_model_call",
]
