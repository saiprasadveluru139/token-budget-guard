from token_budget_guard import BudgetPolicy, BudgetScope, SqliteBudgetStorage, TokenBudgetGuard

USER_SCOPE = BudgetScope(user_identifier="user-1", feature_name="summarize")


def test_usage_survives_a_new_guard_over_the_same_database_file(tmp_path):
    database_file_path = str(tmp_path / "budgets.db")
    first_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=SqliteBudgetStorage(database_file_path),
    )
    reservation = first_guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)
    first_guard.settle(reservation, actual_total_token_count=130)

    second_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=SqliteBudgetStorage(database_file_path),
    )
    status = second_guard.get_budget_status(USER_SCOPE)
    assert status.settled_token_count == 130
    assert status.remaining_token_count == 370


def test_outstanding_reservation_survives_a_restart(tmp_path):
    database_file_path = str(tmp_path / "budgets.db")
    first_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=SqliteBudgetStorage(database_file_path),
    )
    reservation = first_guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)

    second_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=SqliteBudgetStorage(database_file_path),
    )
    second_guard.settle(reservation, actual_total_token_count=140)
    assert second_guard.get_budget_status(USER_SCOPE).settled_token_count == 140
