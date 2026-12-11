from token_budget_guard import BudgetPolicy, BudgetScope, RedisBudgetStorage, TokenBudgetGuard

USER_SCOPE = BudgetScope(user_identifier="user-1", feature_name="summarize")


class FakeRedisClient:
    """The smallest client with the redis.Redis get/set shape used here."""

    def __init__(self):
        self.values_by_key = {}

    def get(self, key):
        value = self.values_by_key.get(key)
        return value.encode("utf-8") if value is not None else None

    def set(self, key, value):
        self.values_by_key[key] = value


def test_usage_is_shared_between_guards_over_the_same_redis_client():
    redis_client = FakeRedisClient()
    first_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=RedisBudgetStorage(redis_client),
    )
    reservation = first_guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)
    first_guard.settle(reservation, actual_total_token_count=130)

    second_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=RedisBudgetStorage(redis_client),
    )
    status = second_guard.get_budget_status(USER_SCOPE)
    assert status.settled_token_count == 130
    assert status.remaining_token_count == 370


def test_outstanding_reservation_can_be_settled_by_another_guard():
    redis_client = FakeRedisClient()
    first_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=RedisBudgetStorage(redis_client),
    )
    reservation = first_guard.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)

    second_guard = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=RedisBudgetStorage(redis_client),
    )
    second_guard.settle(reservation, actual_total_token_count=140)
    assert second_guard.get_budget_status(USER_SCOPE).settled_token_count == 140


def test_key_prefix_separates_namespaces_on_one_redis_client():
    redis_client = FakeRedisClient()
    guard_a = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=RedisBudgetStorage(redis_client, key_prefix="app-a:"),
    )
    guard_b = TokenBudgetGuard(
        BudgetPolicy(token_budget_for_the_period=500),
        storage_backend=RedisBudgetStorage(redis_client, key_prefix="app-b:"),
    )
    reservation = guard_a.reserve(USER_SCOPE, "model-a", estimated_prompt_token_count=100, maximum_output_tokens=50)
    guard_a.settle(reservation, actual_total_token_count=130)
    assert guard_b.get_budget_status(USER_SCOPE).settled_token_count == 0
    assert any(key.startswith("app-a:") for key in redis_client.values_by_key)
