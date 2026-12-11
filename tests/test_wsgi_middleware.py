"""Tests for the WSGI budget middleware, driven with a hand-built environ."""

import io
import json

import pytest

from token_budget_guard import BudgetPolicy, BudgetScope, TokenBudgetGuard
from token_budget_guard.web_framework_middleware import (
    ACTUAL_USAGE_REPORT_KEY,
    WsgiBudgetMiddleware,
    budget_scope_from_headers,
)

FEATURE_NAME = "chat-endpoint"


def scope_extractor(headers):
    return budget_scope_from_headers(headers, feature_name=FEATURE_NAME)


def make_middleware(application, token_budget=10_000, maximum_output_tokens=200):
    guard = TokenBudgetGuard(BudgetPolicy(token_budget_for_the_period=token_budget))
    middleware = WsgiBudgetMiddleware(
        application,
        guard,
        scope_extractor,
        requested_model_name="some-model",
        maximum_output_tokens_per_request=maximum_output_tokens,
    )
    return middleware, guard


def make_environ(request_body: bytes = b"", user_identifier: str = "user-1") -> dict:
    return {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/chat",
        "CONTENT_LENGTH": str(len(request_body)),
        "CONTENT_TYPE": "application/json",
        "HTTP_X_USER_ID": user_identifier,
        "wsgi.input": io.BytesIO(request_body),
    }


def run_wsgi_request(middleware, environ):
    captured_response = {}

    def start_response(status, response_headers, exc_info=None):
        captured_response["status"] = status
        captured_response["headers"] = dict(response_headers)

    response_body = b"".join(middleware(environ, start_response))
    return captured_response, response_body


def echo_application(environ, start_response):
    request_body = environ["wsgi.input"].read()
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"echo:" + request_body]


def test_a_request_within_budget_reaches_the_application_and_settles_the_reservation():
    middleware, guard = make_middleware(echo_application)

    captured_response, response_body = run_wsgi_request(
        middleware, make_environ(request_body=b"hello model")
    )

    assert captured_response["status"] == "200 OK"
    # The application still read the full body after the middleware read it.
    assert response_body == b"echo:hello model"
    status = guard.get_budget_status(BudgetScope(user_identifier="user-1", feature_name=FEATURE_NAME))
    assert status.reserved_token_count == 0
    assert status.settled_token_count > 0


def test_application_reported_usage_replaces_the_reservation_estimate():
    def reporting_application(environ, start_response):
        environ[ACTUAL_USAGE_REPORT_KEY] = 432
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"done"]

    middleware, guard = make_middleware(reporting_application)

    run_wsgi_request(middleware, make_environ(request_body=b"hello model"))

    status = guard.get_budget_status(BudgetScope(user_identifier="user-1", feature_name=FEATURE_NAME))
    assert status.settled_token_count == 432


def test_an_over_budget_request_gets_a_429_and_the_application_is_never_called():
    application_was_called = False

    def recording_application(environ, start_response):
        nonlocal application_was_called
        application_was_called = True
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"done"]

    middleware, guard = make_middleware(recording_application, token_budget=50)

    captured_response, response_body = run_wsgi_request(
        middleware, make_environ(request_body=b"a request body")
    )

    assert application_was_called is False
    assert captured_response["status"] == "429 Too Many Requests"
    assert captured_response["headers"]["Content-Type"] == "application/json"
    parsed_body = json.loads(response_body)
    assert parsed_body["error"] == "token_budget_exceeded"
    assert parsed_body["remaining_token_count"] == 50


def test_an_application_exception_releases_the_reservation():
    def failing_application(environ, start_response):
        raise RuntimeError("handler crashed")

    middleware, guard = make_middleware(failing_application)

    with pytest.raises(RuntimeError, match="handler crashed"):
        run_wsgi_request(middleware, make_environ(request_body=b"hello"))

    status = guard.get_budget_status(BudgetScope(user_identifier="user-1", feature_name=FEATURE_NAME))
    assert status.reserved_token_count == 0
    assert status.settled_token_count == 0


def test_each_user_gets_a_separate_budget():
    middleware, guard = make_middleware(echo_application, token_budget=300, maximum_output_tokens=200)

    run_wsgi_request(middleware, make_environ(request_body=b"hello", user_identifier="user-a"))
    captured_response, _ = run_wsgi_request(
        middleware, make_environ(request_body=b"hello", user_identifier="user-a")
    )
    assert captured_response["status"] == "429 Too Many Requests"

    captured_response, _ = run_wsgi_request(
        middleware, make_environ(request_body=b"hello", user_identifier="user-b")
    )
    assert captured_response["status"] == "200 OK"
