"""Non-owner repeat collapse for the v3 card projection (``CONVERSATIONS_V3_QUALITY_GUARDS``, default on).

Three or more consecutive repeats of one sentence or clause of at least three words, in any script (ASCII and
non-ASCII alike), collapse to one occurrence. It applies inside a segment and across a run of consecutive
segments. Owner speech is never dropped or rewritten. Pure: no IO. Only the card's projected transcript is
filtered; recording segments and audio never change.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from utils.conversations.v3.word_floor import text_word_count

REPEAT_MIN_RUN = 3
REPEAT_MIN_WORDS = 3

_CLAUSES = re.compile(r'[^.!?。！？,，;；]+[.!?。！？,，;；]*')


def _get(segment: Any, name: str, default: Any = None) -> Any:
    return segment.get(name, default) if isinstance(segment, Mapping) else getattr(segment, name, default)


def _norm(text: str) -> str:
    folded = unicodedata.normalize('NFKC', text).casefold()
    return ' '.join(re.sub(r'[.!?。！？,，;；"“”\'‘’]+', ' ', folded).split())


def default_is_owner(segment: Any) -> bool:
    """Confident owner speech: ``is_user`` or a positive ``user`` identity decision."""
    status = _get(segment, 'speaker_identity_status')
    return _get(segment, 'is_user') is True or str(getattr(status, 'value', status)) == 'user'


def collapse_text(text: str) -> tuple[str, int]:
    """``(text, removed)``: runs of REPEAT_MIN_RUN+ identical clauses (>= REPEAT_MIN_WORDS words) kept once."""
    clauses = [clause for clause in _CLAUSES.findall(text or '') if clause.strip()]
    if len(clauses) < REPEAT_MIN_RUN:
        return text, 0
    out: list[str] = []
    removed = 0
    index = 0
    while index < len(clauses):
        key = _norm(clauses[index])
        end = index + 1
        while end < len(clauses) and _norm(clauses[end]) == key:
            end += 1
        run = end - index
        if key and run >= REPEAT_MIN_RUN and text_word_count(key) >= REPEAT_MIN_WORDS:
            out.append(clauses[index])
            removed += run - 1
        else:
            out.extend(clauses[index:end])
        index = end
    if not removed:
        return text, 0
    return ' '.join(clause.strip() for clause in out), removed


def collapse_segments(
    segments: Sequence[Any], *, is_owner: Callable[[Any], bool] = default_is_owner
) -> tuple[list[Any], int]:
    """``(segments, removed)``: intra-segment loops collapse, then runs of 3+ consecutive non-owner segments
    with the same text keep their first. Owner segments pass untouched (and end a run)."""
    kept: list[Any] = []
    removed = 0
    run_key, run_len = None, 0
    for segment in segments:
        if is_owner(segment):
            kept.append(segment)
            run_key, run_len = None, 0
            continue
        text = str(_get(segment, 'text', '') or '')
        collapsed, inner = collapse_text(text) if isinstance(segment, Mapping) else (text, 0)
        if inner:
            # Only a mapping row (the planner's projection) is rewritten; other rows keep their text uncounted.
            removed += inner
            segment = {**segment, 'text': collapsed}
        key = _norm(collapsed)
        if key and key == run_key and text_word_count(key) >= REPEAT_MIN_WORDS:
            run_len += 1
            if run_len == REPEAT_MIN_RUN:
                # A third copy proves a loop: the run collapses to its first segment.
                kept.pop()
                removed += 2
                continue
            if run_len > REPEAT_MIN_RUN:
                removed += 1
                continue
        else:
            run_key, run_len = key, 1
        kept.append(segment)
    return kept, removed
