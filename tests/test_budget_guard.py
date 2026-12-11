import pytest

from token_budget_guard import (
    BudgetExceededError,
    BudgetPolicy,
    BudgetScope,
    ModelNotAllowedError,
    TokenBudgetGuard,
    UnknownReservationError,
)


def build_guard(**policy_overrides):
    policy_values = {"token_budget_for_the_period": 1_000}
    policy_values.update(policy_overrides)
    return TokenBudgetGuard(BudgetPolicy(**policy_values))


USER_SCOPE = BudgetScope(user_identifier="user-1", feature_name="chat")


def test_reserve_and_settle_updates_status():
    guard = build_guard()
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)
    status_after_reserve = guard.get_budget_status(USER_SCOPE)
    assert status_after_reserve.reserved_token_count == 150
    guard.settle(reservation, actual_total_token_count=120)
    status_after_settle = guard.get_budget_status(USER_SCOPE)
    assert status_after_settle.reserved_token_count == 0
    assert status_after_settle.settled_token_count == 120
    assert status_after_settle.remaining_token_count == 880


def test_reservation_over_the_hard_cap_is_refused_before_the_call():
    guard = build_guard()
    guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=900, maximum_output_tokens=50)
    with pytest.raises(BudgetExceededError) as raised_error:
        guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)
    assert raised_error.value.remaining_token_count == 50


def test_release_frees_the_reservation_in_full():
    guard = build_guard()
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=500, maximum_output_tokens=100)
    guard.release(reservation)
    assert guard.get_budget_status(USER_SCOPE).reserved_token_count == 0


def test_settling_an_unknown_reservation_is_an_error():
    guard = build_guard()
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=10, maximum_output_tokens=10)
    guard.release(reservation)
    with pytest.raises(UnknownReservationError):
        guard.settle(reservation, actual_total_token_count=5)


def test_scopes_have_independent_budgets():
    guard = build_guard()
    other_scope = BudgetScope(user_identifier="user-2", feature_name="chat")
    guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=900, maximum_output_tokens=100)
    assert guard.get_budget_status(other_scope).remaining_token_count == 1_000


def test_model_outside_the_allowlist_is_refused():
    guard = build_guard(allowed_model_names=("model-a",))
    with pytest.raises(ModelNotAllowedError):
        guard.reserve(USER_SCOPE, "model-b", estimated_prompt_token_count=10, maximum_output_tokens=10)


def test_server_cap_limits_the_output_tokens_a_caller_may_reserve():
    guard = build_guard(maximum_output_tokens_per_call=100)
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=0, maximum_output_tokens=900)
    assert reservation.reserved_token_count == 100
    assert guard.effective_maximum_output_tokens(None) == 100
    assert guard.effective_maximum_output_tokens(50) == 50


def test_soft_cap_downgrades_the_model_choice():
    guard = build_guard(soft_cap_fraction=0.8, downgrade_model_name="model-cheap")
    assert guard.choose_model_for_call(USER_SCOPE, "model-a") == "model-a"
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=800, maximum_output_tokens=50)
    guard.settle(reservation, actual_total_token_count=850)
    assert guard.choose_model_for_call(USER_SCOPE, "model-a") == "model-cheap"


def test_model_choice_is_refused_once_the_hard_cap_is_reached():
    guard = build_guard()
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=900, maximum_output_tokens=100)
    guard.settle(reservation, actual_total_token_count=1_000)
    with pytest.raises(BudgetExceededError):
        guard.choose_model_for_call(USER_SCOPE, "model-a")


def test_reserve_for_prompt_text_uses_the_estimator():
    guard = build_guard()
    reservation = guard.reserve_for_prompt_text(USER_SCOPE, "model-a", "a" * 40, maximum_output_tokens=10)
    assert reservation.reserved_token_count == 20


def test_usage_resets_when_the_period_rolls_over():
    current_time = [1_000.0]
    guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=100, budget_period_in_seconds=60),
        current_time_function=lambda: current_time[0],
    )
    reservation = guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=90, maximum_output_tokens=10)
    guard.settle(reservation, actual_total_token_count=100)
    assert guard.get_budget_status(USER_SCOPE).remaining_token_count == 0
    current_time[0] += 61
    assert guard.get_budget_status(USER_SCOPE).remaining_token_count == 100


def test_scope_requires_at_least_one_identifier():
    with pytest.raises(ValueError):
        BudgetScope()
