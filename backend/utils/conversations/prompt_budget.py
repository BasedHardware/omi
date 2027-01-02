"""Pure prompt limits, usable without loading public chat's database and rate limiter."""

from typing import NamedTuple

LLM_TEXT_LIMIT = 300_000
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


class CompactTurn(NamedTuple):
    segment_id: str
    display_key: str
    body: str
    restart: bool = False
    raw_segment_id: str | None = None

    @property
    def source_id(self) -> str:
        return self.raw_segment_id if self.raw_segment_id is not None else self.segment_id

    def line(self, previous: str | None = None) -> str:
        key = '' if not self.restart and self.display_key == previous else f' {self.display_key}'
        return f'[{self.segment_id}{key}] {self.body}'


def bounded_turns(turns: list[CompactTurn], max_chars: int = LLM_TEXT_LIMIT) -> list[CompactTurn]:
    """Select complete turns. A tail cannot inherit the omitted speaker's identity."""
    costs = [len(turn.line(turns[i - 1].display_key if i else None)) + 2 for i, turn in enumerate(turns)]
    if sum(costs) - 2 <= max_chars:
        return turns
    head, tail = head_tail_sizes(max_chars)
    end = 0
    while end < len(turns) and costs[end] <= head:
        head -= costs[end]
        end += 1
    # Use any space left by the head for whole tail turns, including the
    # display key that may have been omitted in the original run.
    tail += head
    start = len(turns)
    while start > end and len(turns[start - 1].line()) <= tail:
        start -= 1
        tail -= costs[start]
    if start == len(turns):
        return turns[:end]
    return turns[:end] + [turns[start]._replace(restart=True)] + turns[start + 1 :]


def render_turns(turns: list[CompactTurn]) -> str:
    return '\n\n'.join(turn.line(turns[i - 1].display_key if i else None) for i, turn in enumerate(turns))
