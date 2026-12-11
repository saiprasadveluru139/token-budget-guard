"""Estimate how many tokens a piece of text will use.

Exact token counts depend on the model's tokenizer, which this library does
not bundle. The default estimator is a documented, deterministic heuristic:
roughly four characters per token for English-like text, with a minimum of
one token for any non-empty text. Callers who need exact counts can pass
their own counting function to :class:`TokenBudgetGuard`.
"""

from __future__ import annotations

from typing import Callable, Iterable

CHARACTERS_PER_TOKEN_ESTIMATE = 4


def estimate_token_count(text: str) -> int:
    """Return a deterministic estimate of the token count of ``text``."""
    if not text:
        return 0
    return max(1, (len(text) + CHARACTERS_PER_TOKEN_ESTIMATE - 1) // CHARACTERS_PER_TOKEN_ESTIMATE)


def estimate_token_count_for_messages(messages: Iterable[dict]) -> int:
    """Estimate the token count of chat-style message dictionaries.

    Each message contributes the estimate for its ``content`` text (string
    content, or the ``text`` parts of a content list) plus a small fixed
    per-message overhead for the role and framing.
    """
    per_message_overhead_tokens = 4
    total_token_count = 0
    for message in messages:
        total_token_count += per_message_overhead_tokens
        content = message.get("content", "")
        if isinstance(content, str):
            total_token_count += estimate_token_count(content)
        elif isinstance(content, list):
            for content_part in content:
                if isinstance(content_part, dict) and isinstance(content_part.get("text"), str):
                    total_token_count += estimate_token_count(content_part["text"])
        role = message.get("role")
        if isinstance(role, str):
            total_token_count += estimate_token_count(role)
    return total_token_count


TokenCountingFunction = Callable[[str], int]
