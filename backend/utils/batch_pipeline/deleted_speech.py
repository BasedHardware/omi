"""The deletions that hide sound of a time (``docs/listen_pusher_pipeline/sync-and-recovery.md``).

Sound can become text long after it was recorded: accepted sound waits in a queue, and a phone sends a lost file
days later. Such sound names no conversation, so only its time tells that a person deleted it. The rule for each word
is in ``backend-go/internal/adapters/batchconv/deleted_speech.go``. Here are the parts of it that Python needs: to show
hidden sound again (``utils/support/late_sound.py``), and to leave its audio out (``go_session_audio.py``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from config.recorded_time_tolerances import MAX_EPISODE_SECONDS, RECORDING_START_SKEW_SECONDS
from database import deleted_intervals as reads

# A conversation is created when it starts, or up to about half an hour later (measured December 2026).
CREATION_LAG_SECONDS = 3600
Span = tuple[float, float]


def marks_near(client: Any, uid: str, first: float, last: float) -> list[dict]:
    """The marks that hide sound of ``[first, last]``."""
    marks = reads.marks_created_between(
        client, uid, _when(first - MAX_EPISODE_SECONDS), _when(last + CREATION_LAG_SECONDS)
    )
    margin = RECORDING_START_SKEW_SECONDS
    near = []
    for mark in marks:
        start = _seconds(mark.get('started_at')) or _seconds(mark.get('created_at'))
        end = _seconds(mark.get('finished_at'))
        if not _hides(mark) or start is None:
            continue
        reach = start + MAX_EPISODE_SECONDS if end is None else end
        if start - margin < last and first < reach + margin:
            near.append(mark)
    return near


def _hides(mark: dict) -> bool:
    """A person's own delete, unless an operator let its late sound be shown.

    Only a person's own delete stores ``client_session_id``, empty or not. The server also marks the empty sessions and
    the recordings it clears.
    """
    return 'client_session_id' in mark and mark.get('late_sound_shown_at') is None


def without(spans: list[Span], cuts: list[Span]) -> list[Span]:
    for low, high in cuts:
        spans = [
            piece
            for start, end in spans
            for piece in ((start, min(end, low)), (max(start, high), end))
            if piece[0] < piece[1]
        ]
    return spans


def _seconds(value: Any) -> float | None:
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()


def _when(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, timezone.utc)
