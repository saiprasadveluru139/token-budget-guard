"""Runnable demo: one user, one feature, a budget that runs out.

Run it with:

    python examples/demo_budget_guard.py

It simulates model calls (no network, no API key): each "call" reserves
tokens, reports a made-up actual usage, and settles. Watch the model get
downgraded at the soft cap and the final call get refused at the hard cap.
"""

from token_budget_guard import (
    BudgetExceededError,
    BudgetPolicy,
    BudgetScope,
    TokenBudgetGuard,
)

budget_guard = TokenBudgetGuard(
    BudgetPolicy(
        token_budget_for_the_period=1_000,
        soft_cap_fraction=0.8,
        downgrade_model_name="small-fast-model",
        maximum_output_tokens_per_call=100,
    )
)
user_scope = BudgetScope(user_identifier="demo-user", feature_name="chat")

simulated_actual_usage_per_call = [420, 400, 150, 100]

for call_number, simulated_actual_usage in enumerate(simulated_actual_usage_per_call, start=1):
    chosen_model_name = budget_guard.choose_model_for_call(user_scope, "large-best-model")
    try:
        reservation = budget_guard.reserve_for_prompt_text(
            user_scope,
            chosen_model_name,
            prompt_text="Summarize this support conversation for me.",
            maximum_output_tokens=100,
        )
    except BudgetExceededError as budget_error:
        print(f"call {call_number}: REFUSED before any model call — {budget_error}")
        break
    budget_guard.settle(reservation, actual_total_token_count=simulated_actual_usage)
    status = budget_guard.get_budget_status(user_scope)
    print(
        f"call {call_number}: model={chosen_model_name} settled={simulated_actual_usage} "
        f"total_settled={status.settled_token_count} remaining={status.remaining_token_count}"
    )
