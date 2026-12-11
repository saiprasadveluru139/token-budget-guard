from token_budget_guard import estimate_token_count, estimate_token_count_for_messages


def test_empty_text_counts_as_zero_tokens():
    assert estimate_token_count("") == 0


def test_short_text_counts_at_least_one_token():
    assert estimate_token_count("hi") == 1


def test_estimate_grows_with_length():
    assert estimate_token_count("a" * 40) == 10
    assert estimate_token_count("a" * 41) == 11


def test_messages_estimate_includes_content_and_overhead():
    messages = [{"role": "user", "content": "a" * 40}]
    assert estimate_token_count_for_messages(messages) > estimate_token_count("a" * 40)


def test_messages_estimate_reads_text_parts_of_content_lists():
    messages = [{"role": "user", "content": [{"type": "text", "text": "a" * 40}]}]
    assert estimate_token_count_for_messages(messages) >= 10
