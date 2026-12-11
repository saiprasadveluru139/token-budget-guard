"""Tests for the ASGI budget middleware, driven with hand-built scopes."""

import asyncio
import json

import pytest

from token_budget_guard import BudgetPolicy, BudgetScope, TokenBudgetGuard
from token_budget_guard.web_framework_middleware import (
    ACTUAL_USAGE_REPORT_KEY,
    AsgiBudgetMiddleware,
    budget_scope_from_headers,
)

FEATURE_NAME = "chat-endpoint"


def scope_extractor(headers):
    return budget_scope_from_headers(headers, feature_name=FEATURE_NAME)


def make_middleware(application, token_budget=10_000, maximum_output_tokens=200):
    guard = TokenBudgetGuard(BudgetPolicy(token_budget_for_the_period=token_budget))
    middleware = AsgiBudgetMiddleware(
        application,
        guard,
        scope_extractor,
        requested_model_name="some-model",
        maximum_output_tokens_per_request=maximum_output_tokens,
    )
    return middleware, guard


def run_asgi_request(middleware, request_body: bytes = b"", user_identifier: str = "user-1"):
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/chat",
        "headers": [(b"x-user-id", user_identifier.encode("latin-1"))],
    }
    request_messages = [{"type": "http.request", "body": request_body, "more_body": False}]
    sent_messages = []

    async def receive():
        if request_messages:
            return request_messages.pop(0)
        return {"type": "http.disconnect"}

    async def send(message):
        sent_messages.append(message)

    asyncio.run(middleware(scope, receive, send))
    return scope, sent_messages


def response_status_and_body(sent_messages):
    status = None
    body = b""
    for message in sent_messages:
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            body += message.get("body", b"")
    return status, body


async def echo_application(scope, receive, send):
    request_message = await receive()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"echo:" + request_message.get("body", b"")})


def test_a_request_within_budget_reaches_the_application_and_settles_the_reservation():
    middleware, guard = make_middleware(echo_application)

    _, sent_messages = run_asgi_request(middleware, request_body=b"hello model")

    status, body = response_status_and_body(sent_messages)
    assert status == 200
    # The application still received the full body after the middleware read it.
    assert body == b"echo:hello model"
    budget_status = guard.get_budget_status(
        BudgetScope(user_identifier="user-1", feature_name=FEATURE_NAME)
    )
    assert budget_status.reserved_token_count == 0
    assert budget_status.settled_token_count > 0


def test_application_reported_usage_replaces_the_reservation_estimate():
    async def reporting_application(scope, receive, send):
        scope[ACTUAL_USAGE_REPORT_KEY] = 777
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"done"})

    middleware, guard = make_middleware(reporting_application)

    run_asgi_request(middleware, request_body=b"hello model")

    budget_status = guard.get_budget_status(
        BudgetScope(user_identifier="user-1", feature_name=FEATURE_NAME)
    )
    assert budget_status.settled_token_count == 777


def test_an_over_budget_request_gets_a_429_and_the_application_is_never_called():
    application_was_called = False

    async def recording_application(scope, receive, send):
        nonlocal application_was_called
        application_was_called = True
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"done"})

    middleware, guard = make_middleware(recording_application, token_budget=50)

    _, sent_messages = run_asgi_request(middleware, request_body=b"a request body")

    assert application_was_called is False
    status, body = response_status_and_body(sent_messages)
    assert status == 429
    parsed_body = json.loads(body)
    assert parsed_body["error"] == "token_budget_exceeded"
    assert parsed_body["remaining_token_count"] == 50


def test_an_application_exception_releases_the_reservation():
    async def failing_application(scope, receive, send):
        raise RuntimeError("handler crashed")

    middleware, guard = make_middleware(failing_application)

    with pytest.raises(RuntimeError, match="handler crashed"):
        run_asgi_request(middleware, request_body=b"hello")

    budget_status = guard.get_budget_status(
        BudgetScope(user_identifier="user-1", feature_name=FEATURE_NAME)
    )
    assert budget_status.reserved_token_count == 0
    assert budget_status.settled_token_count == 0


def test_non_http_scopes_pass_straight_through():
    middleware, guard = make_middleware(echo_application)
    received_scope_types = []

    async def lifespan_application(scope, receive, send):
        received_scope_types.append(scope["type"])

    middleware._asgi_application = lifespan_application
    asyncio.run(middleware({"type": "lifespan"}, None, None))

    assert received_scope_types == ["lifespan"]
