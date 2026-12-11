"""Tests for run_guarded_model_call: reserve, call, settle in one helper."""

from types import SimpleNamespace

import pytest

from token_budget_guard import (
    BudgetExceededError,
    BudgetPolicy,
    BudgetScope,
    TokenBudgetGuard,
)
from token_budget_guard.guarded_model_call import (
    extract_reported_total_token_count,
    run_guarded_model_call,
)

SCOPE = BudgetScope(user_identifier="user-1", feature_name="chat")


def make_guard(**policy_overrides) -> TokenBudgetGuard:
    policy_arguments = {"token_budget_for_the_period": 10_000}
    policy_arguments.update(policy_overrides)
    return TokenBudgetGuard(BudgetPolicy(**policy_arguments))


def test_settles_with_usage_from_an_attribute_shaped_response():
    guard = make_guard()

    def fake_model_call(model_name, maximum_output_tokens):
        return SimpleNamespace(
            text="the answer",
            usage=SimpleNamespace(total_tokens=321),
        )

    result = run_guarded_model_call(
        guard,
        SCOPE,
        requested_model_name="some-model",
        prompt_text="a short prompt",
        maximum_output_tokens=200,
        model_call_function=fake_model_call,
    )

    assert result.model_response.text == "the answer"
    assert result.model_name_used == "some-model"
    assert result.settled_token_count == 321
    assert result.usage_was_reported_by_the_provider is True
    status = guard.get_budget_status(SCOPE)
    assert status.settled_token_count == 321
    assert status.reserved_token_count == 0


def test_settles_with_usage_from_a_mapping_shaped_response():
    guard = make_guard()

    result = run_guarded_model_call(
        guard,
        SCOPE,
        requested_model_name="some-model",
        prompt_text="a short prompt",
        maximum_output_tokens=200,
        model_call_function=lambda model_name, maximum_output_tokens: {
            "choices": [],
            "usage": {"total_tokens": 87},
        },
    )

    assert result.settled_token_count == 87
    assert result.usage_was_reported_by_the_provider is True


def test_unreported_usage_settles_at_the_reserved_amount():
    guard = make_guard()

    result = run_guarded_model_call(
        guard,
        SCOPE,
        requested_model_name="some-model",
        prompt_text="a short prompt",
        maximum_output_tokens=200,
        model_call_function=lambda model_name, maximum_output_tokens: "plain text answer",
    )

    expected_reserved_count = guard._token_counting_function("a short prompt") + 200
    assert result.usage_was_reported_by_the_provider is False
    assert result.settled_token_count == expected_reserved_count
    assert guard.get_budget_status(SCOPE).settled_token_count == expected_reserved_count


def test_the_call_receives_the_policy_capped_output_token_limit():
    guard = make_guard(maximum_output_tokens_per_call=100)
    received_arguments = {}

    def recording_model_call(model_name, maximum_output_tokens):
        received_arguments["maximum_output_tokens"] = maximum_output_tokens
        return SimpleNamespace(usage=SimpleNamespace(total_tokens=10))

    run_guarded_model_call(
        guard,
        SCOPE,
        requested_model_name="some-model",
        prompt_text="prompt",
        maximum_output_tokens=900,
        model_call_function=recording_model_call,
    )

    assert received_arguments["maximum_output_tokens"] == 100


def test_past_the_soft_cap_the_call_uses_the_downgrade_model():
    guard = make_guard(
        token_budget_for_the_period=1_000,
        soft_cap_fraction=0.5,
        downgrade_model_name="small-fast-model",
    )
    guard.settle(
        guard.reserve(SCOPE, "large-best-model", estimated_prompt_token_count=400, maximum_output_tokens=200),
        actual_total_token_count=600,
    )
    received_arguments = {}

    def recording_model_call(model_name, maximum_output_tokens):
        received_arguments["model_name"] = model_name
        return SimpleNamespace(usage=SimpleNamespace(total_tokens=10))

    result = run_guarded_model_call(
        guard,
        SCOPE,
        requested_model_name="large-best-model",
        prompt_text="prompt",
        maximum_output_tokens=100,
        model_call_function=recording_model_call,
    )

    assert received_arguments["model_name"] == "small-fast-model"
    assert result.model_name_used == "small-fast-model"


def test_a_failed_call_releases_the_reservation_and_reraises():
    guard = make_guard()

    def failing_model_call(model_name, maximum_output_tokens):
        raise RuntimeError("provider unavailable")

    with pytest.raises(RuntimeError, match="provider unavailable"):
        run_guarded_model_call(
            guard,
            SCOPE,
            requested_model_name="some-model",
            prompt_text="prompt",
            maximum_output_tokens=100,
            model_call_function=failing_model_call,
        )

    status = guard.get_budget_status(SCOPE)
    assert status.reserved_token_count == 0
    assert status.settled_token_count == 0


def test_an_over_budget_call_never_invokes_the_call_function():
    guard = make_guard(token_budget_for_the_period=50)
    call_function_was_invoked = False

    def recording_model_call(model_name, maximum_output_tokens):
        nonlocal call_function_was_invoked
        call_function_was_invoked = True
        return SimpleNamespace(usage=SimpleNamespace(total_tokens=1))

    with pytest.raises(BudgetExceededError):
        run_guarded_model_call(
            guard,
            SCOPE,
            requested_model_name="some-model",
            prompt_text="prompt",
            maximum_output_tokens=100,
            model_call_function=recording_model_call,
        )

    assert call_function_was_invoked is False


def test_a_custom_usage_extractor_is_used_when_supplied():
    guard = make_guard()

    result = run_guarded_model_call(
        guard,
        SCOPE,
        requested_model_name="some-model",
        prompt_text="prompt",
        maximum_output_tokens=100,
        model_call_function=lambda model_name, maximum_output_tokens: {"my_usage_field": 55},
        actual_usage_extractor=lambda response: response["my_usage_field"],
    )

    assert result.settled_token_count == 55
    assert result.usage_was_reported_by_the_provider is True


def test_extract_reported_total_token_count_ignores_unusable_shapes():
    assert extract_reported_total_token_count(None) is None
    assert extract_reported_total_token_count("text") is None
    assert extract_reported_total_token_count({"usage": {"total_tokens": "many"}}) is None
    assert extract_reported_total_token_count({"usage": {}}) is None
    assert extract_reported_total_token_count(SimpleNamespace(usage=SimpleNamespace())) is None
