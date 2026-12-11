"""The budget policy: how much each scope may spend, and on which models."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class BudgetScope:
    """Identifies whose budget a model call draws from.

    A scope is the combination of a user, a feature, and a tenant. Any part
    may be left empty, but at least one part must be set, so every call is
    attributed to something.
    """

    user_identifier: str = ""
    feature_name: str = ""
    tenant_identifier: str = ""

    def __post_init__(self) -> None:
        if not (self.user_identifier or self.feature_name or self.tenant_identifier):
            raise ValueError(
                "A budget scope needs at least one of user_identifier, "
                "feature_name, or tenant_identifier."
            )

    @property
    def storage_key(self) -> str:
        return (
            f"tenant={self.tenant_identifier}\n"
            f"user={self.user_identifier}\n"
            f"feature={self.feature_name}"
        )


@dataclass(frozen=True)
class BudgetPolicy:
    """The rules one budget is enforced with.

    ``token_budget_for_the_period`` is the hard cap: reservations that would
    push reserved-plus-settled usage past it are refused before the model
    call happens. ``budget_period_in_seconds`` controls when usage resets;
    leave it as ``None`` for a budget that never resets on its own.

    ``soft_cap_fraction`` (0 to 1) is where the downgrade behaviour starts:
    once settled-plus-reserved usage reaches that fraction of the budget,
    :meth:`TokenBudgetGuard.choose_model_for_call` returns the downgrade
    model instead of the requested one, when a downgrade is configured.

    ``allowed_model_names`` empty means every model is allowed.
    ``maximum_output_tokens_per_call`` caps the ``max_tokens`` a caller may
    request, so one call cannot ask for an unbounded completion.
    """

    token_budget_for_the_period: int
    budget_period_in_seconds: float | None = None
    soft_cap_fraction: float = 0.8
    allowed_model_names: tuple[str, ...] = ()
    downgrade_model_name: str | None = None
    maximum_output_tokens_per_call: int | None = None

    def __post_init__(self) -> None:
        if self.token_budget_for_the_period <= 0:
            raise ValueError("token_budget_for_the_period must be positive.")
        if self.budget_period_in_seconds is not None and self.budget_period_in_seconds <= 0:
            raise ValueError("budget_period_in_seconds must be positive when set.")
        if not 0 < self.soft_cap_fraction <= 1:
            raise ValueError("soft_cap_fraction must be greater than 0 and at most 1.")
        if self.maximum_output_tokens_per_call is not None and self.maximum_output_tokens_per_call <= 0:
            raise ValueError("maximum_output_tokens_per_call must be positive when set.")
        if self.downgrade_model_name is not None and not self.downgrade_model_name:
            raise ValueError("downgrade_model_name must not be an empty string.")

    def is_model_allowed(self, model_name: str) -> bool:
        return not self.allowed_model_names or model_name in self.allowed_model_names

    @property
    def soft_cap_token_count(self) -> float:
        return self.token_budget_for_the_period * self.soft_cap_fraction


@dataclass
class BudgetUsageSnapshot:
    """Settled and reserved token totals for one scope in one period."""

    settled_token_count: int = 0
    reserved_token_count: int = 0
    period_started_at_timestamp: float = 0.0
    reservation_records_by_identifier: dict = field(default_factory=dict)

    @property
    def total_committed_token_count(self) -> int:
        return self.settled_token_count + self.reserved_token_count
