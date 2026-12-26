"""The deletions that hide sound of a time (``docs/listen_pusher_pipeline/sync-and-recovery.md``).

Sound can become text long after it was recorded: accepted sound waits in a queue, and a phone sends a lost file
days later. Such sound names no conversation, so only its time tells that a person deleted it. The rule for each word
is in ``backend-go/internal/adapters/batchconv/deleted_speech.go``. Here are the parts of it that Python needs: to show
hidden sound again (``utils/support/late_sound.py``), to leave its audio out (``go_session_audio.py``), and to keep a
second recording from bringing the conversation back (``utils/conversations/v3/deleted_copies.py``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from config.recorded_time_tolerances import MAX_EPISODE_SECONDS, RECORDING_START_SKEW_SECONDS
from database import deleted_intervals as reads

# A conversation is created when it starts, or up to about half an hour later (measured December 2026).
CREATION_LAG_SECONDS = 3600
Span = tuple[float, float]


def marks_around(client: Any, uid: str, first: float, last: float) -> list[dict]:
    """Every mark that may meet ``[first, last]``: at most ``MARK_PAGE``, the newest."""
    return reads.marks_created_between(
        client, uid, _when(first - MAX_EPISODE_SECONDS), _when(last + CREATION_LAG_SECONDS)
    )


def hiding(marks: list[dict], first: float, last: float) -> list[dict]:
    """Those that hide sound of this time: not the ones an operator opened."""
    return [mark for mark in own_deletes(marks, first, last) if mark.get('late_sound_shown_at') is None]


def own_deletes(marks: list[dict], first: float, last: float) -> list[dict]:
    """What a person deleted in ``[first, last]``.

    Only a person's own delete stores ``client_session_id``, empty or not. The server also marks the empty sessions and
    the recordings it clears.
    """
    margin = RECORDING_START_SKEW_SECONDS
    near = []
    for mark in marks:
        start, end = start_of(mark), seconds(mark.get('finished_at'))
        if 'client_session_id' not in mark or start is None:
            continue
        reach = start + MAX_EPISODE_SECONDS if end is None else end
        if start - margin < last and first < reach + margin:
            near.append(mark)
    return near


def start_of(mark: dict) -> float | None:
    return seconds(mark.get('started_at')) or seconds(mark.get('created_at'))


def without(spans: list[Span], cuts: list[Span]) -> list[Span]:
    for low, high in cuts:
        spans = [
            piece
            for start, end in spans
            for piece in ((start, min(end, low)), (max(start, high), end))
            if piece[0] < piece[1]
        ]
    return spans


def seconds(value: Any) -> float | None:
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()


def _when(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, timezone.utc)
