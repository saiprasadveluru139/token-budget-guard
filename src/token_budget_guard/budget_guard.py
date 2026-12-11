"""The guard itself: reserve before the call, settle after it.

The pattern is the one a payment hold uses:

1. ``reserve`` — before calling the model, reserve the estimated cost of
   the call (prompt estimate + the output tokens you are about to allow).
   If the reservation would pass the hard budget cap, it is refused and no
   model call should be made.
2. ``settle`` — after the call, settle the reservation with the actual
   token usage the provider reported. The difference is released.
3. ``release`` — if the call never happened or failed before usage was
   reported, release the reservation in full.

Reserving first is what makes the budget hold under concurrency: ten
simultaneous calls each see the other nine's reservations, so they cannot
all slip under the cap at once.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Callable

from .budget_policy import BudgetPolicy, BudgetScope, BudgetUsageSnapshot
from .budget_storage import BudgetStorageBackend, InMemoryBudgetStorage
from .token_counting import TokenCountingFunction, estimate_token_count


class BudgetExceededError(Exception):
    """A reservation would push the scope past its hard budget cap."""

    def __init__(self, scope: BudgetScope, requested_token_count: int, remaining_token_count: int):
        self.scope = scope
        self.requested_token_count = requested_token_count
        self.remaining_token_count = remaining_token_count
        super().__init__(
            f"Token budget exceeded: this call needs {requested_token_count} tokens but only "
            f"{remaining_token_count} remain in the current period."
        )


class ModelNotAllowedError(Exception):
    """The requested model is not on the policy's allowlist."""

    def __init__(self, model_name: str, allowed_model_names: tuple[str, ...]):
        self.model_name = model_name
        self.allowed_model_names = allowed_model_names
        super().__init__(
            f"Model '{model_name}' is not allowed by this budget policy. "
            f"Allowed models: {', '.join(allowed_model_names)}."
        )


class UnknownReservationError(Exception):
    """A settle or release named a reservation that does not exist."""


@dataclass(frozen=True)
class BudgetReservation:
    reservation_identifier: str
    scope: BudgetScope
    reserved_token_count: int
    model_name: str


@dataclass(frozen=True)
class BudgetStatus:
    scope: BudgetScope
    settled_token_count: int
    reserved_token_count: int
    token_budget_for_the_period: int
    remaining_token_count: int
    soft_cap_reached: bool


class TokenBudgetGuard:
    """Enforces one :class:`BudgetPolicy` over a storage backend."""

    def __init__(
        self,
        budget_policy: BudgetPolicy,
        storage_backend: BudgetStorageBackend | None = None,
        token_counting_function: TokenCountingFunction = estimate_token_count,
        current_time_function: Callable[[], float] = time.time,
    ) -> None:
        self._budget_policy = budget_policy
        self._storage_backend = storage_backend if storage_backend is not None else InMemoryBudgetStorage()
        self._token_counting_function = token_counting_function
        self._current_time_function = current_time_function

    # -- model selection -------------------------------------------------

    def check_model_is_allowed(self, model_name: str) -> None:
        if not self._budget_policy.is_model_allowed(model_name):
            raise ModelNotAllowedError(model_name, self._budget_policy.allowed_model_names)

    def effective_maximum_output_tokens(self, requested_maximum_output_tokens: int | None) -> int | None:
        """Apply the server-set per-call output cap to a caller's request."""
        policy_cap = self._budget_policy.maximum_output_tokens_per_call
        if policy_cap is None:
            return requested_maximum_output_tokens
        if requested_maximum_output_tokens is None:
            return policy_cap
        return min(requested_maximum_output_tokens, policy_cap)

    def choose_model_for_call(self, scope: BudgetScope, requested_model_name: str) -> str:
        """Return the model a call should use, downgrading past the soft cap.

        Raises :class:`ModelNotAllowedError` for a model outside the
        allowlist (including a configured downgrade model that is not on
        it), and :class:`BudgetExceededError` once the hard cap is reached.
        """
        self.check_model_is_allowed(requested_model_name)
        with self._storage_lock():
            usage_snapshot = self._load_current_usage_snapshot(scope)
        status = self._status_from_snapshot(scope, usage_snapshot)
        if status.remaining_token_count <= 0:
            raise BudgetExceededError(scope, requested_token_count=1, remaining_token_count=0)
        downgrade_model_name = self._budget_policy.downgrade_model_name
        if status.soft_cap_reached and downgrade_model_name and downgrade_model_name != requested_model_name:
            self.check_model_is_allowed(downgrade_model_name)
            return downgrade_model_name
        return requested_model_name

    # -- reserve / settle / release --------------------------------------

    def reserve(
        self,
        scope: BudgetScope,
        model_name: str,
        estimated_prompt_token_count: int,
        maximum_output_tokens: int,
    ) -> BudgetReservation:
        if estimated_prompt_token_count < 0:
            raise ValueError("estimated_prompt_token_count must not be negative.")
        effective_maximum_output_tokens = self.effective_maximum_output_tokens(maximum_output_tokens)
        if effective_maximum_output_tokens is None or effective_maximum_output_tokens <= 0:
            raise ValueError("A reservation needs a positive maximum output token count.")
        self.check_model_is_allowed(model_name)
        total_reserved_token_count = estimated_prompt_token_count + effective_maximum_output_tokens
        with self._storage_lock():
            usage_snapshot = self._load_current_usage_snapshot(scope)
            remaining_token_count = (
                self._budget_policy.token_budget_for_the_period - usage_snapshot.total_committed_token_count
            )
            if total_reserved_token_count > remaining_token_count:
                raise BudgetExceededError(scope, total_reserved_token_count, max(remaining_token_count, 0))
            reservation_identifier = uuid.uuid4().hex
            usage_snapshot.reservation_records_by_identifier[reservation_identifier] = {
                "reserved_token_count": total_reserved_token_count,
                "model_name": model_name,
            }
            usage_snapshot.reserved_token_count += total_reserved_token_count
            self._storage_backend.save_usage_snapshot(scope.storage_key, usage_snapshot)
        return BudgetReservation(
            reservation_identifier=reservation_identifier,
            scope=scope,
            reserved_token_count=total_reserved_token_count,
            model_name=model_name,
        )

    def reserve_for_prompt_text(
        self, scope: BudgetScope, model_name: str, prompt_text: str, maximum_output_tokens: int
    ) -> BudgetReservation:
        """Reserve using the configured token counting function on raw text."""
        return self.reserve(
            scope=scope,
            model_name=model_name,
            estimated_prompt_token_count=self._token_counting_function(prompt_text),
            maximum_output_tokens=maximum_output_tokens,
        )

    def settle(self, reservation: BudgetReservation, actual_total_token_count: int) -> None:
        """Settle a reservation with the provider's reported actual usage."""
        if actual_total_token_count < 0:
            raise ValueError("actual_total_token_count must not be negative.")
        with self._storage_lock():
            usage_snapshot = self._load_current_usage_snapshot(reservation.scope)
            reservation_record = usage_snapshot.reservation_records_by_identifier.pop(
                reservation.reservation_identifier, None
            )
            if reservation_record is None:
                raise UnknownReservationError(
                    f"No outstanding reservation with identifier {reservation.reservation_identifier}."
                )
            usage_snapshot.reserved_token_count -= int(reservation_record["reserved_token_count"])
            usage_snapshot.settled_token_count += actual_total_token_count
            self._storage_backend.save_usage_snapshot(reservation.scope.storage_key, usage_snapshot)

    def release(self, reservation: BudgetReservation) -> None:
        """Release a reservation in full when no usage will be settled."""
        with self._storage_lock():
            usage_snapshot = self._load_current_usage_snapshot(reservation.scope)
            reservation_record = usage_snapshot.reservation_records_by_identifier.pop(
                reservation.reservation_identifier, None
            )
            if reservation_record is None:
                raise UnknownReservationError(
                    f"No outstanding reservation with identifier {reservation.reservation_identifier}."
                )
            usage_snapshot.reserved_token_count -= int(reservation_record["reserved_token_count"])
            self._storage_backend.save_usage_snapshot(reservation.scope.storage_key, usage_snapshot)

    # -- status ------------------------------------------------------------

    def get_budget_status(self, scope: BudgetScope) -> BudgetStatus:
        with self._storage_lock():
            usage_snapshot = self._load_current_usage_snapshot(scope)
        return self._status_from_snapshot(scope, usage_snapshot)

    def _status_from_snapshot(self, scope: BudgetScope, usage_snapshot: BudgetUsageSnapshot) -> BudgetStatus:
        remaining_token_count = max(
            self._budget_policy.token_budget_for_the_period - usage_snapshot.total_committed_token_count, 0
        )
        return BudgetStatus(
            scope=scope,
            settled_token_count=usage_snapshot.settled_token_count,
            reserved_token_count=usage_snapshot.reserved_token_count,
            token_budget_for_the_period=self._budget_policy.token_budget_for_the_period,
            remaining_token_count=remaining_token_count,
            soft_cap_reached=usage_snapshot.total_committed_token_count >= self._budget_policy.soft_cap_token_count,
        )

    # -- internals ---------------------------------------------------------

    def _storage_lock(self):
        storage_lock = getattr(self._storage_backend, "storage_lock", None)
        if storage_lock is not None:
            return storage_lock
        # A caller-supplied backend without a lock gets a per-call no-op
        # context; such a backend is responsible for its own atomicity.
        import contextlib

        return contextlib.nullcontext()

    def _load_current_usage_snapshot(self, scope: BudgetScope) -> BudgetUsageSnapshot:
        usage_snapshot = self._storage_backend.load_usage_snapshot(scope.storage_key)
        current_timestamp = self._current_time_function()
        if usage_snapshot is None:
            return BudgetUsageSnapshot(period_started_at_timestamp=current_timestamp)
        period_in_seconds = self._budget_policy.budget_period_in_seconds
        if period_in_seconds is not None and current_timestamp >= usage_snapshot.period_started_at_timestamp + period_in_seconds:
            # The period has rolled over. Outstanding reservations from the
            # old period are dropped with it; a caller settling one of them
            # afterwards gets an UnknownReservationError and can re-check
            # status instead of corrupting the new period's totals.
            fresh_snapshot = BudgetUsageSnapshot(period_started_at_timestamp=current_timestamp)
            self._storage_backend.save_usage_snapshot(scope.storage_key, fresh_snapshot)
            return fresh_snapshot
        return usage_snapshot
