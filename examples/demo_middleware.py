"""Runnable demo: a WSGI endpoint under the budget middleware.

Run it with:

    python examples/demo_middleware.py

No server and no network: the demo builds WSGI requests by hand and
passes them through the middleware, exactly as a framework would. The
wrapped application pretends to call a model and reports 250 tokens of
actual usage per request through the middleware's report key. The
budget is 600 tokens, so the third request is refused with a 429
before the application runs.
"""

import io
import json

from token_budget_guard import (
    ACTUAL_USAGE_REPORT_KEY,
    BudgetPolicy,
    BudgetScope,
    TokenBudgetGuard,
    WsgiBudgetMiddleware,
    budget_scope_from_headers,
)

SIMULATED_ACTUAL_USAGE_PER_REQUEST = 250


def chat_application(environ, start_response):
    request_body = environ["wsgi.input"].read().decode("utf-8")
    environ[ACTUAL_USAGE_REPORT_KEY] = SIMULATED_ACTUAL_USAGE_PER_REQUEST
    start_response("200 OK", [("Content-Type", "application/json")])
    response = {"answer": f"simulated answer to: {request_body}"}
    return [json.dumps(response).encode("utf-8")]


budget_guard = TokenBudgetGuard(BudgetPolicy(token_budget_for_the_period=600))
middleware = WsgiBudgetMiddleware(
    chat_application,
    budget_guard,
    scope_extractor=lambda headers: budget_scope_from_headers(headers, feature_name="chat"),
    requested_model_name="some-model",
    maximum_output_tokens_per_request=200,
)

for request_number in range(1, 4):
    request_body = b"What is the refund policy?"
    environ = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/chat",
        "CONTENT_LENGTH": str(len(request_body)),
        "CONTENT_TYPE": "application/json",
        "HTTP_X_USER_ID": "demo-user",
        "wsgi.input": io.BytesIO(request_body),
    }
    captured = {}

    def start_response(status, response_headers, exc_info=None):
        captured["status"] = status

    response_body = b"".join(middleware(environ, start_response)).decode("utf-8")
    status = budget_guard.get_budget_status(
        BudgetScope(user_identifier="demo-user", feature_name="chat")
    )
    print(
        f"request {request_number}: HTTP {captured['status']} body={response_body} "
        f"total_settled={status.settled_token_count} remaining={status.remaining_token_count}"
    )
