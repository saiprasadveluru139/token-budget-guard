"""Web framework middleware: put a whole HTTP endpoint under the guard.

The guarded-call helper covers applications that call the model
themselves. These middleware classes cover the other common shape — an
HTTP endpoint whose handler spends tokens — by wrapping the application
itself:

- before the request reaches the application, the middleware identifies
  the budget scope from the request headers, estimates the request
  body's token count, and reserves that estimate plus the configured
  per-request output allowance. If the reservation would pass the hard
  cap, the application is never called and the client gets a
  ``429 Too Many Requests`` response with a JSON explanation.
- after the application responds, the reservation is settled: with the
  actual usage when the application reported it (see
  :data:`ACTUAL_USAGE_REPORT_KEY`), otherwise with the full reserved
  amount, so an unreported request is never free.
- if the application raises, the reservation is released in full and
  the exception propagates.

Both classes follow their protocol with the standard library only, so
they work with any WSGI application (Django, Flask, a bare ``wsgiref``
app) or ASGI application (FastAPI, Starlette, a bare ASGI callable)
without this package taking a dependency on any framework.

How an application reports actual usage: while handling the request,
set the environ/scope entry named by :data:`ACTUAL_USAGE_REPORT_KEY` to
the integer total token count the provider reported, e.g.
``environ["token_budget_guard.actual_total_token_count"] = 812`` in
WSGI, or the same key in the ASGI ``scope`` dict. The middleware reads
it after the response body has been produced.
"""

from __future__ import annotations

import io
import json
from typing import Any, Callable, Mapping

from .budget_guard import BudgetExceededError, TokenBudgetGuard
from .budget_policy import BudgetScope

ACTUAL_USAGE_REPORT_KEY = "token_budget_guard.actual_total_token_count"

ScopeExtractorFunction = Callable[[Mapping[str, str]], BudgetScope]


def budget_scope_from_headers(
    headers: Mapping[str, str],
    user_header_name: str = "x-user-id",
    tenant_header_name: str | None = "x-tenant-id",
    feature_name: str = "",
) -> BudgetScope:
    """Build a scope from request headers — the ready-made extractor.

    Reads the user identifier from ``user_header_name`` and, when
    ``tenant_header_name`` is given, the tenant identifier from that
    header; ``feature_name`` is fixed per endpoint, so one middleware
    instance per route gives each feature its own budget line. Header
    names are matched lower-cased, as both middleware classes normalise
    them before calling the extractor.
    """
    return BudgetScope(
        user_identifier=headers.get(user_header_name, ""),
        feature_name=feature_name,
        tenant_identifier=headers.get(tenant_header_name, "") if tenant_header_name else "",
    )


def _budget_exceeded_response_body(error: BudgetExceededError) -> bytes:
    return json.dumps(
        {
            "error": "token_budget_exceeded",
            "message": str(error),
            "remaining_token_count": error.remaining_token_count,
        }
    ).encode("utf-8")


def _reported_actual_usage(container: Mapping[str, Any]) -> int | None:
    reported_value = container.get(ACTUAL_USAGE_REPORT_KEY)
    if isinstance(reported_value, int) and not isinstance(reported_value, bool) and reported_value >= 0:
        return reported_value
    return None


class WsgiBudgetMiddleware:
    """WSGI middleware that reserves before, and settles after, each request.

    ``scope_extractor`` receives the request headers as a mapping with
    lower-cased names and returns the :class:`BudgetScope` the request
    draws from; :func:`budget_scope_from_headers` covers the common
    header-based case. ``requested_model_name`` and
    ``maximum_output_tokens_per_request`` describe the model call the
    endpoint is expected to make — the reservation holds the estimated
    request-body tokens plus that output allowance.
    """

    def __init__(
        self,
        wsgi_application: Callable,
        budget_guard: TokenBudgetGuard,
        scope_extractor: ScopeExtractorFunction,
        requested_model_name: str,
        maximum_output_tokens_per_request: int,
    ) -> None:
        self._wsgi_application = wsgi_application
        self._budget_guard = budget_guard
        self._scope_extractor = scope_extractor
        self._requested_model_name = requested_model_name
        self._maximum_output_tokens_per_request = maximum_output_tokens_per_request

    def __call__(self, environ: dict, start_response: Callable) -> list[bytes]:
        headers = self._headers_from_environ(environ)
        scope = self._scope_extractor(headers)
        request_body_text = self._read_and_replace_request_body(environ)
        try:
            reservation = self._budget_guard.reserve_for_prompt_text(
                scope,
                self._requested_model_name,
                request_body_text,
                maximum_output_tokens=self._maximum_output_tokens_per_request,
            )
        except BudgetExceededError as budget_error:
            response_body = _budget_exceeded_response_body(budget_error)
            start_response(
                "429 Too Many Requests",
                [
                    ("Content-Type", "application/json"),
                    ("Content-Length", str(len(response_body))),
                ],
            )
            return [response_body]
        try:
            response_body_chunks = self._wsgi_application(environ, start_response)
            try:
                collected_response_body = [chunk for chunk in response_body_chunks]
            finally:
                close_method = getattr(response_body_chunks, "close", None)
                if close_method is not None:
                    close_method()
        except BaseException:
            self._budget_guard.release(reservation)
            raise
        reported_total_token_count = _reported_actual_usage(environ)
        self._budget_guard.settle(
            reservation,
            reported_total_token_count
            if reported_total_token_count is not None
            else reservation.reserved_token_count,
        )
        return collected_response_body

    @staticmethod
    def _headers_from_environ(environ: Mapping[str, Any]) -> dict[str, str]:
        headers: dict[str, str] = {}
        for key, value in environ.items():
            if key.startswith("HTTP_"):
                headers[key[len("HTTP_") :].replace("_", "-").lower()] = str(value)
        if environ.get("CONTENT_TYPE"):
            headers["content-type"] = str(environ["CONTENT_TYPE"])
        return headers

    @staticmethod
    def _read_and_replace_request_body(environ: dict) -> str:
        content_length = int(environ.get("CONTENT_LENGTH") or 0)
        input_stream = environ.get("wsgi.input")
        if content_length <= 0 or input_stream is None:
            return ""
        request_body_bytes = input_stream.read(content_length)
        # The application still has to read the body itself, so hand it a
        # fresh stream over the bytes just consumed.
        environ["wsgi.input"] = io.BytesIO(request_body_bytes)
        return request_body_bytes.decode("utf-8", errors="replace")


class AsgiBudgetMiddleware:
    """ASGI middleware with the same reserve → settle behaviour as the WSGI one.

    Non-HTTP scopes (lifespan, websocket) pass straight through to the
    application: this middleware budgets HTTP requests only. The request
    body is read in full before the application runs — the reservation
    needs its token estimate — and replayed to the application through a
    replacement ``receive`` callable, so the application still sees the
    body exactly as the client sent it.
    """

    def __init__(
        self,
        asgi_application: Callable,
        budget_guard: TokenBudgetGuard,
        scope_extractor: ScopeExtractorFunction,
        requested_model_name: str,
        maximum_output_tokens_per_request: int,
    ) -> None:
        self._asgi_application = asgi_application
        self._budget_guard = budget_guard
        self._scope_extractor = scope_extractor
        self._requested_model_name = requested_model_name
        self._maximum_output_tokens_per_request = maximum_output_tokens_per_request

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope.get("type") != "http":
            await self._asgi_application(scope, receive, send)
            return
        headers = {
            header_name.decode("latin-1").lower(): header_value.decode("latin-1")
            for header_name, header_value in scope.get("headers", [])
        }
        budget_scope = self._scope_extractor(headers)
        request_body_bytes, receive_replay = await self._read_request_body(receive)
        try:
            reservation = self._budget_guard.reserve_for_prompt_text(
                budget_scope,
                self._requested_model_name,
                request_body_bytes.decode("utf-8", errors="replace"),
                maximum_output_tokens=self._maximum_output_tokens_per_request,
            )
        except BudgetExceededError as budget_error:
            response_body = _budget_exceeded_response_body(budget_error)
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(response_body)).encode("latin-1")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": response_body})
            return
        try:
            await self._asgi_application(scope, receive_replay, send)
        except BaseException:
            self._budget_guard.release(reservation)
            raise
        reported_total_token_count = _reported_actual_usage(scope)
        self._budget_guard.settle(
            reservation,
            reported_total_token_count
            if reported_total_token_count is not None
            else reservation.reserved_token_count,
        )

    @staticmethod
    async def _read_request_body(receive: Callable) -> tuple[bytes, Callable]:
        """Consume the request body, and build a receive that replays it."""
        collected_body_chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                break
            if message["type"] == "http.request":
                collected_body_chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
        full_request_body = b"".join(collected_body_chunks)
        replay_has_been_sent = False

        async def receive_replay() -> dict:
            nonlocal replay_has_been_sent
            if not replay_has_been_sent:
                replay_has_been_sent = True
                return {"type": "http.request", "body": full_request_body, "more_body": False}
            return await receive()

        return full_request_body, receive_replay
