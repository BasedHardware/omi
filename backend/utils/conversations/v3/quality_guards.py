"""Card-projection guards for v3 cards (``CONVERSATIONS_V3_QUALITY_GUARDS``, default on): the cross-speaker echo trim.

Two adjacent non-owner segments of one scope with different diarizer labels whose times truly overlap (starts
within ``ECHO_START_REACH``; ``ECHO_GAP`` is zero, so a restatement after even a brief silence is kept), where one
repeats a run of at least ``ECHO_MIN_TOKENS`` words of the other, are one utterance picked up twice by the
diarizer. The echo is dropped, or the shared run is trimmed from the later segment when at least
``ECHO_MIN_REMAINDER`` of its own words remain. Owner speech is never touched and short agreements (under
``ECHO_MIN_TOKENS`` words) never qualify. Only the card's projected transcript changes; recording segments and
audio never do.

Pure: no IO.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

from utils.conversations.v3 import pre_filter
from utils.conversations.v3.pre_filter import default_is_owner, normalize, segment_field

ECHO_MIN_TOKENS = 5
ECHO_CONTAINMENT = 0.80
ECHO_START_REACH = 2.0
# Silence allowed between the two segments, in seconds: zero requires a true time overlap (touching is not one).
ECHO_GAP = 0.0
ECHO_MIN_REMAINDER = 3


def _label(segment: Any) -> str:
    label = segment_field(segment, 'speaker')
    if label is None or label == '':
        label = segment_field(segment, 'speaker_id')
    return '' if label is None else str(label)


def _words(text: str) -> list[tuple[str, int]]:
    """``(token, word index)`` pairs: each whitespace word of ``text`` normalized as ``pre_filter`` does."""
    return [(token, index) for index, word in enumerate(text.split()) for token in normalize(word).split()]


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _near(left: Any, right: Any) -> bool:
    a0, a1, b0, b1 = (_float(segment_field(s, k)) for s in (left, right) for k in ('start', 'end'))
    if a0 is None or b0 is None:
        return False
    a1, b1 = a0 if a1 is None else a1, b0 if b1 is None else b1
    return abs(b0 - a0) <= ECHO_START_REACH and b0 < a1 + ECHO_GAP and a0 < b1 + ECHO_GAP


def _echo_pair(left: Any, right: Any, is_owner: Callable[[Any], bool]) -> bool:
    if not (isinstance(left, Mapping) and isinstance(right, Mapping)) or is_owner(left) or is_owner(right):
        return False
    left_label, right_label = _label(left), _label(right)
    if not left_label or not right_label or left_label == right_label:
        return False
    return segment_field(left, 'speaker_id_scope') == segment_field(right, 'speaker_id_scope') and _near(left, right)


def echo_run(shorter: list[str], longer: list[str]) -> tuple[int, int, int] | None:
    """``(start in shorter, start in longer, size)`` of the shared run when ``shorter`` echoes ``longer``."""
    n = len(shorter)
    if n < ECHO_MIN_TOKENS or n > len(longer):
        return None
    if longer[:n] == shorter:
        return 0, 0, n
    if longer[-n:] == shorter:
        return 0, len(longer) - n, n
    match = SequenceMatcher(None, shorter, longer, autojunk=False).find_longest_match(0, n, 0, len(longer))
    if match.size >= ECHO_MIN_TOKENS and match.size >= ECHO_CONTAINMENT * n:
        return match.a, match.b, match.size
    return None


def _trimmed(segment: Mapping[str, Any], words: list[tuple[str, int]], start: int, size: int) -> dict[str, Any] | None:
    """``segment`` without the shared run at its start or end; None when the run is inside it or fewer than
    ECHO_MIN_REMAINDER unique words would remain. A word straddling the run's edge stays whole."""
    if start == 0:
        rest = words[size:]
    elif start + size == len(words):
        rest = words[:start]
    else:
        return None
    if len({token for token, _ in rest}) < ECHO_MIN_REMAINDER:
        return None
    original = str(segment.get('text') or '').split()
    low, high = (rest[0][1], len(original)) if start == 0 else (0, rest[-1][1] + 1)
    return {**segment, 'text': ' '.join(original[low:high])}


def trim_echoes(
    segments: Sequence[Any], *, is_owner: Callable[[Any], bool] = default_is_owner
) -> tuple[list[Any], int]:
    """``(segments, changed)``: each adjacent cross-label echo dropped or trimmed (see the module docstring).

    The later segment loses the shared run when enough of its own words remain; otherwise the shorter of the two
    is dropped."""
    kept: list[Any] = []
    changed = 0
    for segment in segments:
        left = kept[-1] if kept else None
        if left is None or not _echo_pair(left, segment, is_owner):
            kept.append(segment)
            continue
        left_words = _words(str(left.get('text') or ''))
        right_words = _words(str(segment.get('text') or ''))
        left_tokens, right_tokens = [t for t, _ in left_words], [t for t, _ in right_words]
        right_shorter = len(right_tokens) <= len(left_tokens)
        run = echo_run(right_tokens, left_tokens) if right_shorter else echo_run(left_tokens, right_tokens)
        if run is None:
            kept.append(segment)
            continue
        changed += 1
        # The shared run's place in the later segment: its own start when it is the shorter one.
        trimmed = _trimmed(segment, right_words, run[0] if right_shorter else run[1], run[2])
        if trimmed is not None:
            kept.append(trimmed)
        elif not right_shorter:
            kept[-1] = segment  # the earlier, shorter segment was the echo
    return kept, changed


def _owner_compared(resolution: Any) -> bool:
    if resolution is None:
        return False
    status = segment_field(resolution, 'status')
    return (
        str(getattr(status, 'value', status)) == 'resolved'
        and segment_field(resolution, 'owner_profile_compared') is True
    )


def project_segments(segments: Sequence[Any], *, language: Any = None, resolution: Any = None) -> tuple[list[Any], int]:
    """The card projection's guards in order: ``pre_filter.collapse_segments`` (repeat loops and script
    islands), then the echo trim."""
    collapsed, removed = pre_filter.collapse_segments(
        segments, language=language, owner_compared=_owner_compared(resolution)
    )
    trimmed, changed = trim_echoes(collapsed)
    return trimmed, removed + changed
