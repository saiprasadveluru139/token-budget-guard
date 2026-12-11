"""Run one model call under the guard, in a single helper.

The reserve → settle pattern from :class:`TokenBudgetGuard` takes four
steps by hand (choose the model, reserve, call, settle or release). This
module wraps those steps for the common case — one prompt in, one response
out — so a call site reads as one line and cannot forget to release the
reservation when the call fails:

    result = run_guarded_model_call(
        guard, scope,
        requested_model_name="large-best-model",
        prompt_text=prompt_text,
        maximum_output_tokens=500,
        model_call_function=call_my_provider,
    )
    answer = result.model_response

The model call function is invoked with two keyword arguments,
``model_name`` (the model to actually use — the requested one, or the
policy's downgrade model once the soft cap is reached) and
``maximum_output_tokens`` (the caller's request after the policy's
server-set per-call cap has been applied). What it returns is up to the
caller; the helper only inspects the return value to find the usage the
provider reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .budget_guard import TokenBudgetGuard
from .budget_policy import BudgetScope

ModelCallFunction = Callable[..., Any]
ActualUsageExtractorFunction = Callable[[Any], "int | None"]


@dataclass(frozen=True)
class GuardedModelCallResult:
    """What one guarded call produced and what it cost the budget."""

    model_response: Any
    model_name_used: str
    settled_token_count: int
    usage_was_reported_by_the_provider: bool


def extract_reported_total_token_count(model_response: Any) -> int | None:
    """Read a provider-reported total token count off a response, if any.

    Two shapes are recognised, matching the common provider clients:

    - attribute shape: ``response.usage.total_tokens`` (OpenAI-style
      client objects), and
    - mapping shape: ``response["usage"]["total_tokens"]`` (raw JSON
      response bodies).

    Anything else — including a response with no usage at all — returns
    ``None`` rather than raising, so the caller can fall back to settling
    with the reserved amount.
    """
    try:
        usage_record = getattr(model_response, "usage", None)
        if usage_record is not None:
            total_token_count = getattr(usage_record, "total_tokens", None)
            if isinstance(total_token_count, int) and not isinstance(total_token_count, bool):
                return total_token_count
        if isinstance(model_response, dict):
            usage_mapping = model_response.get("usage")
            if isinstance(usage_mapping, dict):
                total_token_count = usage_mapping.get("total_tokens")
                if isinstance(total_token_count, int) and not isinstance(total_token_count, bool):
                    return total_token_count
    except Exception:
        return None
    return None


def run_guarded_model_call(
    budget_guard: TokenBudgetGuard,
    scope: BudgetScope,
    requested_model_name: str,
    prompt_text: str,
    maximum_output_tokens: int,
    model_call_function: ModelCallFunction,
    actual_usage_extractor: ActualUsageExtractorFunction | None = None,
) -> GuardedModelCallResult:
    """Reserve, call, and settle one model call under the budget guard.

    Raises :class:`BudgetExceededError` before the call function is
    invoked when the reservation would pass the hard cap, and
    :class:`ModelNotAllowedError` for a model outside the allowlist. If
    the call function itself raises, the reservation is released in full
    and the exception propagates unchanged.

    After a successful call, the reservation is settled with the usage
    the provider reported, read by ``actual_usage_extractor`` when one is
    supplied and by :func:`extract_reported_total_token_count` otherwise.
    When no usage can be read (or the extractor fails), the reservation
    is settled at the full reserved amount — the conservative choice, so
    an unreported call is never free — and the result's
    ``usage_was_reported_by_the_provider`` is ``False``.
    """
    model_name_to_use = budget_guard.choose_model_for_call(scope, requested_model_name)
    reservation = budget_guard.reserve_for_prompt_text(
        scope,
        model_name_to_use,
        prompt_text,
        maximum_output_tokens=maximum_output_tokens,
    )
    try:
        model_response = model_call_function(
            model_name=model_name_to_use,
            maximum_output_tokens=budget_guard.effective_maximum_output_tokens(maximum_output_tokens),
        )
    except BaseException:
        budget_guard.release(reservation)
        raise
    usage_extractor = actual_usage_extractor or extract_reported_total_token_count
    try:
        reported_total_token_count = usage_extractor(model_response)
    except Exception:
        reported_total_token_count = None
    if reported_total_token_count is None:
        budget_guard.settle(reservation, reservation.reserved_token_count)
        return GuardedModelCallResult(
            model_response=model_response,
            model_name_used=model_name_to_use,
            settled_token_count=reservation.reserved_token_count,
            usage_was_reported_by_the_provider=False,
        )
    budget_guard.settle(reservation, reported_total_token_count)
    return GuardedModelCallResult(
        model_response=model_response,
        model_name_used=model_name_to_use,
        settled_token_count=reported_total_token_count,
        usage_was_reported_by_the_provider=True,
    )
