"""The clock offset of a device-sync copy against the captures that cover it (``sync_repeats``, projection only).

A pendant's safety copy is timed by its own clock. Measured on three owner days, the offset between a sync
recording and the live lines it repeats was 11–121 s at the median on 24 of 31 recording/card pairs, and it drifts
inside one recording (the sync timeline runs progressively ahead of or behind the live one). ``sync_repeats``
matches a phrase only within ``WINDOW`` (10 s) of recorded time, so such a copy was shown beside the speech it
repeats.

``Offsets`` estimates the offset from anchors: an ``ANCHOR_WORDS``-word phrase that occurs once in the sync
recording and exactly once in the covering lines within ``ANCHOR_REACH`` of it. Anchors of one recording are taken
in recorded order without overlapping one another. An anchor counts only when a neighbouring anchor (within
``NEIGHBOURS`` on either side) agrees with it within ``AGREE``; fewer than two such anchors in a recording means
no correction at all, which is the matcher's behaviour before this rule. A sync word's instant is then shifted by
the median offset of the ``NEIGHBOURS * 2 + 1`` agreeing anchors nearest to it (at most ``LOCAL_REACH`` away), so a
drifting offset is followed. The matcher, ``WINDOW``, ``MIN_REPEAT_WORDS``, the word-by-word continuation and
single use of each covering phrase are unchanged around the corrected instant. Pure: no IO.
"""

from __future__ import annotations

import bisect
import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Sequence

import regex

ANCHOR_WORDS = 8
ANCHOR_REACH = 180.0
AGREE = 5.0
NEIGHBOURS = 2
LOCAL_REACH = 600.0
MIN_ANCHORS = 2

_SPACED_WEIGHT = 3
_UNSPACED_WEIGHT = 2
_UNSPACED_CHAR = regex.compile(
    r'(?V1)^[\p{L}&&[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}'
    r'\p{scx=Thai}\p{scx=Lao}\p{scx=Khmer}\p{scx=Myanmar}]]'
)

Phrase = tuple[str, ...]


def _token_weight(token: str) -> int:
    return _UNSPACED_WEIGHT if not token.isascii() and _UNSPACED_CHAR.match(token) else _SPACED_WEIGHT


def _anchor_end(weights: list[int], position: int) -> int | None:
    target = ANCHOR_WORDS * _SPACED_WEIGHT
    n = len(weights)
    if position + ANCHOR_WORDS > n:
        return None
    end = position + ANCHOR_WORDS
    total = sum(weights[position:end])
    while total < target and end < n:
        total += weights[end]
        end += 1
    return end if total >= target else None


def covering_index(covers: Iterable[tuple[float, list[str], float]]) -> dict[Phrase, list[float]]:
    """``ANCHOR_WORDS``-word phrases of the covering lines -> sorted instants of their first word.

    ``covers`` are ``(origin, tokens, step)``: a line's start (epoch seconds), its words and the seconds per word."""
    return stream_index(
        (tokens, [origin + step * (i + 0.5) for i in range(len(tokens))]) for origin, tokens, step in covers
    )


def stream_index(streams: Iterable[tuple[list[str], list[float]]]) -> dict[Phrase, list[float]]:
    """``covering_index`` of runs of consecutive lines, as ``(tokens, instants)``: a phrase can cross a line break."""
    found: dict[Phrase, list[float]] = {}
    for tokens, instants in streams:
        weights = [_token_weight(token) for token in tokens]
        for i in range(len(tokens)):
            stop = _anchor_end(weights, i)
            if stop is None:
                break
            found.setdefault(tuple(tokens[i:stop]), []).append(instants[i])
    for instants in found.values():
        instants.sort()
    return found


def anchors(
    streams: Sequence[tuple[list[str], list[float]]], index: dict[Phrase, list[float]]
) -> list[tuple[float, float]]:
    """``(sync instant, offset)`` of one sync recording's anchors, in recorded order, none overlapping another.

    ``streams`` are the recording's runs of consecutive lines as ``(tokens, instants)``: an anchor never spans two."""
    stream_weights = [[_token_weight(token) for token in tokens] for tokens, _ in streams]
    counts: Counter[Phrase] = Counter()
    for (tokens, _), weights in zip(streams, stream_weights):
        for i in range(len(tokens)):
            stop = _anchor_end(weights, i)
            if stop is None:
                break
            counts[tuple(tokens[i:stop])] += 1
    found: list[tuple[float, float]] = []
    for (tokens, instants), weights in zip(streams, stream_weights):
        i = 0
        while i < len(tokens):
            stop = _anchor_end(weights, i)
            if stop is None:
                break
            phrase = tuple(tokens[i:stop])
            at = instants[i]
            covered = index.get(phrase) or []
            near = covered[
                bisect.bisect_left(covered, at - ANCHOR_REACH) : bisect.bisect_right(covered, at + ANCHOR_REACH)
            ]
            if counts[phrase] == 1 and len(near) == 1:
                found.append((at, near[0] - at))
                i = stop
            else:
                i += 1
    found.sort()
    return found


def agreeing(found: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The anchors a neighbouring anchor agrees with; empty when fewer than ``MIN_ANCHORS`` remain."""
    kept = [
        anchor
        for i, anchor in enumerate(found)
        if any(
            j != i and abs(found[j][1] - anchor[1]) <= AGREE
            for j in range(max(0, i - NEIGHBOURS), min(len(found), i + NEIGHBOURS + 1))
        )
    ]
    return kept if len(kept) >= MIN_ANCHORS else []


def shift(kept: list[tuple[float, float]]) -> Callable[[float], float]:
    """A sync instant -> its offset: the median of the nearest agreeing anchors within ``LOCAL_REACH``, else 0."""
    if not kept:
        return lambda at: 0.0
    instants = [at for at, _ in kept]
    width = NEIGHBOURS * 2 + 1

    def offset(at: float) -> float:
        middle = bisect.bisect_left(instants, at)
        nearby = sorted(kept[max(0, middle - width) : middle + width], key=lambda anchor: abs(anchor[0] - at))[:width]
        local = [delta for anchor_at, delta in nearby if abs(anchor_at - at) <= LOCAL_REACH]
        return statistics.median(local) if local else 0.0

    return offset
