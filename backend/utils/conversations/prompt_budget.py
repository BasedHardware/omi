"""Pure prompt limits, usable without loading public chat's database and rate limiter."""

LLM_TEXT_LIMIT = 24_000
_TRUNCATION = '\n[... transcript truncated ...]\n'


def head_tail_sizes(available: int) -> tuple[int, int]:
    head = available * 3 // 5
    return head, available - head


def bound_llm_text(text: str, max_chars: int = LLM_TEXT_LIMIT) -> str:
    """Keep the opening and closing evidence, including the marker in the budget."""
    if len(text) <= max_chars:
        return text
    if max_chars <= len(_TRUNCATION):
        return _TRUNCATION[: max(0, max_chars)]
    head, tail = head_tail_sizes(max_chars - len(_TRUNCATION))
    return text[:head] + _TRUNCATION + text[-tail:]
