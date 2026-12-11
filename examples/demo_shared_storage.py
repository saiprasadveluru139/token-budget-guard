"""Demo: two guard instances sharing one Redis-backed budget.

A real deployment passes a real ``redis.Redis`` client; this demo uses a
tiny in-process client with the same ``get``/``set`` shape so it runs
anywhere with no server. Two separate guards (as two application
processes would have) reserve and settle against the same shared budget,
so usage settled through one is visible to the other.
"""

from token_budget_guard import BudgetPolicy, BudgetScope, RedisBudgetStorage, TokenBudgetGuard


class InProcessRedisStandIn:
    def __init__(self):
        self.values_by_key = {}

    def get(self, key):
        value = self.values_by_key.get(key)
        return value.encode("utf-8") if value is not None else None

    def set(self, key, value):
        self.values_by_key[key] = value


def main():
    shared_client = InProcessRedisStandIn()
    policy = BudgetPolicy(token_budget_for_the_period=600)
    scope = BudgetScope(user_identifier="user-42", feature_name="chat")

    first_process_guard = TokenBudgetGuard(policy, storage_backend=RedisBudgetStorage(shared_client))
    second_process_guard = TokenBudgetGuard(policy, storage_backend=RedisBudgetStorage(shared_client))

    reservation = first_process_guard.reserve(scope, "model-a", estimated_prompt_token_count=200, maximum_output_tokens=100)
    first_process_guard.settle(reservation, actual_total_token_count=250)
    print("first guard settled 250 tokens through the shared Redis backend")

    status_seen_by_second = second_process_guard.get_budget_status(scope)
    print(
        f"second guard sees settled={status_seen_by_second.settled_token_count} "
        f"remaining={status_seen_by_second.remaining_token_count}"
    )

    reservation = second_process_guard.reserve(scope, "model-a", estimated_prompt_token_count=200, maximum_output_tokens=100)
    second_process_guard.settle(reservation, actual_total_token_count=250)
    print("second guard settled another 250 tokens")
    print(f"first guard now sees remaining={first_process_guard.get_budget_status(scope).remaining_token_count}")


if __name__ == "__main__":
    main()
