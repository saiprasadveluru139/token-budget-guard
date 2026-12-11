from token_budget_guard import BudgetPolicy, BudgetScope, PostgresBudgetStorage, TokenBudgetGuard

USER_SCOPE = BudgetScope(user_identifier="user-1", feature_name="summarize")


class FakePostgresCursor:
    def __init__(self, shared_rows_by_key):
        self._shared_rows_by_key = shared_rows_by_key
        self._fetched_row = None

    def execute(self, sql, parameters=None):
        normalized_sql = " ".join(sql.split()).lower()
        if normalized_sql.startswith("create table"):
            return
        if normalized_sql.startswith("select serialized_snapshot"):
            value = self._shared_rows_by_key.get(parameters[0])
            self._fetched_row = (value,) if value is not None else None
            return
        if normalized_sql.startswith("insert into"):
            self._shared_rows_by_key[parameters[0]] = parameters[1]
            return
        raise AssertionError(f"Unexpected SQL in fake Postgres cursor: {sql}")

    def fetchone(self):
        return self._fetched_row


class FakePostgresConnection:
    def __init__(self, shared_rows_by_key):
        self._shared_rows_by_key = shared_rows_by_key
        self.committed = False
        self.closed = False

    def cursor(self):
        return FakePostgresCursor(self._shared_rows_by_key)

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


def make_postgres_storage(shared_rows_by_key):
    return PostgresBudgetStorage(connection_factory=lambda: FakePostgresConnection(shared_rows_by_key))


def test_usage_is_shared_between_guards_over_the_same_postgres_database():
    shared_rows_by_key = {}
    first_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=make_postgres_storage(shared_rows_by_key),
    )
    reservation = first_guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)
    first_guard.settle(reservation, actual_total_token_count=130)

    second_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=make_postgres_storage(shared_rows_by_key),
    )
    status = second_guard.get_budget_status(USER_SCOPE)
    assert status.settled_token_count == 130
    assert status.remaining_token_count == 370


def test_outstanding_reservation_can_be_settled_by_another_guard():
    shared_rows_by_key = {}
    first_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=make_postgres_storage(shared_rows_by_key),
    )
    reservation = first_guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)

    second_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=make_postgres_storage(shared_rows_by_key),
    )
    second_guard.settle(reservation, actual_total_token_count=140)
    assert second_guard.get_budget_status(USER_SCOPE).settled_token_count == 140


def test_invalid_table_name_is_rejected():
    import pytest

    with pytest.raises(ValueError):
        PostgresBudgetStorage(
            connection_factory=lambda: FakePostgresConnection({}),
            table_name="bad;name",
        )
