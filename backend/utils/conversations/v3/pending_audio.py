"""Experiment ``pending_audio_card``: one "Transcribing…" row on Home for audio that is not a conversation yet.

From the moment a capture's audio reaches the server until its transcript is merged, Home has nothing to
show for it: the recording row is never listed and the conversation does not exist yet. The batch store
knows that audio, because every unit not merged yet carries ``merge_pending``. This reads the owner's
pending units captured in the last ``WINDOW`` and, when a stretch of them has waited long enough, answers
one unstored row: on the first default Home page of the phone app, and for a read of that row by id (the
app re-reads a processing row by id and drops it on a 404). The row has one id per owner, so it is the
same row while units land and new ones arrive. Nothing is written. Off, nothing is read or served.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence
from uuid import NAMESPACE_URL, uuid5

from config import reliability_experiments
from config.home import home_step_projection_enabled
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

EXPERIMENT = reliability_experiments.PENDING_AUDIO_CARD_FLAG_KEY
# Audio captured longer ago than this is catch-up, not what the owner just recorded.
WINDOW = timedelta(hours=2)
# Units closer than the builder's conversation gap are one stretch of audio.
JOIN_GAP_SECONDS = 300.0
# A stretch shorter than this, or one that has waited less, usually lands before a card would be read.
MIN_AUDIO_SECONDS = 60.0
MIN_WAIT_SECONDS = 60.0
READ_LIMIT = 160
READ_TIMEOUT_SECONDS = 1.5
# The phone app renders a processing row with this tile; other clients keep their list as it is.
PLATFORMS = frozenset({'ios', 'android'})
_WAITING_STATES = frozenset({'ready', 'leased', 'retry', 'result_ready'})
_BLOCKED_RECOVERY = frozenset({'held', 'failed_held', 'cancelled'})


def enabled(uid: str) -> bool:
    return reliability_experiments.enabled(EXPERIMENT, uid)


def card_id(uid: str) -> str:
    return str(uuid5(NAMESPACE_URL, f'v3-pending-audio:{uid}'))


def _number(value: Any) -> Optional[float]:
    return float(value) if type(value) in (int, float) and value > 0 else None


def _waiting(unit: Mapping[str, Any]) -> bool:
    """A unit the queue will serve: not held by the allowance, not dead, not parked by recovery."""
    decision = unit.get('compute_decision')
    return bool(
        unit.get('state') in _WAITING_STATES
        and not (isinstance(decision, Mapping) and decision.get('outcome') == 'held')
        and unit.get('recovery_state') not in _BLOCKED_RECOVERY
    )


def newest_stretch(units: Sequence[Mapping[str, Any]], now: float) -> Optional[tuple[float, float]]:
    """``(start, end)`` in epoch seconds of the newest stretch of waiting audio worth a card, else None."""
    spans = []
    for unit in units:
        start, length, queued = (_number(unit.get(key)) for key in ('capture_at', 'duration_seconds', 'enqueued_at'))
        if start is None or length is None or not _waiting(unit):
            continue
        spans.append((start, start + length, length, queued if queued is not None else now))
    spans.sort()
    stretches: list[list[float]] = []
    for start, end, length, queued in spans:
        if stretches and start - stretches[-1][1] <= JOIN_GAP_SECONDS:
            last = stretches[-1]
            last[1], last[2], last[3] = max(last[1], end), last[2] + length, min(last[3], queued)
        else:
            stretches.append([start, end, length, queued])
    for start, end, audio, queued in reversed(stretches):
        if audio >= MIN_AUDIO_SECONDS and now - queued >= MIN_WAIT_SECONDS:
            return start, end
    return None


def _aware(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def represented(stretch: tuple[float, float], rows: Sequence[Mapping[str, Any]], live: Optional[Mapping]) -> bool:
    """True when Home already shows this audio: a listed row covers part of it, or the open conversation
    ended less than the conversation gap before it, so the builder will add it to that conversation."""
    start, end = stretch
    for row in rows:
        began, finished = _aware(row.get('started_at')), _aware(row.get('finished_at'))
        if began and finished and began.timestamp() < end and finished.timestamp() > start:
            return True
    last = _aware((live or {}).get('finished_at'))
    return bool(last and last.timestamp() >= start - JOIN_GAP_SECONDS)


def row(uid: str, stretch: tuple[float, float]) -> dict[str, Any]:
    start, end = (datetime.fromtimestamp(value, timezone.utc) for value in stretch)
    return {
        'id': card_id(uid),
        'v3_derived': True,
        'created_at': start,
        'started_at': start,
        'finished_at': end,
        'source': 'omi',
        'status': 'processing',
        'tile_state': 'transcribing',
        **({'home_step': 'transcribing'} if home_step_projection_enabled() else {}),
        'discarded': False,
        'title_locked': False,
        'summary_retryable': False,
        'transcript_segments': [],
        'audio_files': [],
        'structured': {'title': '', 'overview': '', 'emoji': '', 'sections': [], 'participants': []},
    }


def _read_units(uid: str, now: datetime) -> list[dict]:
    from database import batch_pipeline_store
    from utils.batch_pipeline.scheduler import owner_key
    from utils.sync.stage import current_stage

    stage = current_stage()
    if stage not in {'prod', 'dev'}:
        return []
    store = batch_pipeline_store.FirestoreStore(f'batch_pipeline_{stage}')
    return batch_pipeline_store.recent_pending(
        store.client,
        store.namespace,
        owner_key(uid),
        (now - WINDOW).timestamp(),
        READ_LIMIT,
        timeout=READ_TIMEOUT_SECONDS,
    )


def _read_live(uid: str, now: datetime) -> Optional[Mapping[str, Any]]:
    from database import conversations_v3_live
    from utils.conversations.v3 import live as v3_live

    return conversations_v3_live.live_window(uid, now=now, max_idle=v3_live.MAX_IDLE, pick=v3_live.active)


def card(
    uid: str,
    rows: Sequence[Mapping[str, Any]] = (),
    *,
    now: Optional[datetime] = None,
    read_units=_read_units,
    read_live=_read_live,
) -> Optional[dict[str, Any]]:
    """The owner's pending-audio row, or None: no waiting stretch, Home already shows it, or a read failed.

    A failed read serves the list without the row; it never fails the request.
    """
    now = now or datetime.now(timezone.utc)
    try:
        stretch = newest_stretch(read_units(uid, now), now.timestamp())
        if stretch is None or represented(stretch, rows, None):
            return None
        # The open conversation is read only once there is a stretch to place.
        if represented(stretch, (), read_live(uid, now)):
            return None
    except Exception as error:
        record_fallback(
            component='other',
            from_mode='pending_audio_card',
            to_mode='none',
            reason='other',
            outcome='degraded',
        )
        logger.warning('event=pending_audio_card outcome=read_failed type=%s', type(error).__name__)
        return None
    return row(uid, stretch)


def serves(uid: str, platform: Optional[str]) -> bool:
    return (platform or '').strip().lower() in PLATFORMS and enabled(uid)
