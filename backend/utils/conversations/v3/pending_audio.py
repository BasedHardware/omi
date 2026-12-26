"""Experiment ``pending_audio_card``: one "Transcribing…" row on Home for audio that is not a conversation yet.

From the moment a capture's audio reaches the server until its transcript is merged, Home has nothing to
show for it: the recording row is never listed and the conversation does not exist yet. The batch store
knows that audio: a unit that is queued, leased or at the vendor has no transcript yet. This reads the
owner's pending units captured in the last ``WINDOW`` and, for a stretch of untranscribed ones, answers one
unstored row from the moment they are queued: on the first default Home page of the phone app, and for a
read of that row by id (the app re-reads a processing row by id and drops it on a 404). The row has one id
per owner, so it is the same row while units land and new ones arrive. Nothing is written. Off, nothing is
read or served.
"""

from __future__ import annotations

import contextvars
import logging
from datetime import datetime, timedelta, timezone
from time import monotonic
from typing import Any, Mapping, Optional, Sequence, cast
from uuid import NAMESPACE_URL, uuid5

from config import reliability_experiments
from config.home import home_step_projection_enabled
from database import batch_pipeline_store, conversations_v3_live
from database.deleted_time import deleted_intervals
from utils.executors import conversation_list_executor
from utils.sync.stage import current_stage

logger = logging.getLogger(__name__)

EXPERIMENT = reliability_experiments.PENDING_AUDIO_CARD_FLAG_KEY
# Audio captured longer ago than this is catch-up, not what the owner just recorded.
WINDOW = timedelta(hours=2)
# Units closer than the builder's conversation gap are one stretch of audio.
JOIN_GAP_SECONDS = 300.0
# A stretch shorter than this usually lands before a card would be read.
MIN_AUDIO_SECONDS = 60.0
# Audio whose last unit ended less than this ago may still be arriving: the app draws its own capture row.
QUIET_SECONDS = 120.0
READ_LIMIT = 160
# The unit read is earliest first. A full page is followed from its last capture time, so a long queue
# still reaches its newest audio; past this many pages the card stands on the newest audio read.
READ_PAGES = 3
READ_TIMEOUT_SECONDS = 1.5
DETAIL_READ_BUDGET_SECONDS = 4.0
# Conversations that ended since the stretch began; a stretch is at most WINDOW old, so these are few.
WINDOW_READ_LIMIT = 100
# The phone app renders a processing row with this tile; other clients keep their list as it is.
PLATFORMS = frozenset({'ios', 'android'})
# Not ``result_ready``: that audio is transcribed. A silent result, or one the merge leaves aside, keeps
# ``merge_pending`` for hours, and a row for it would say "Transcribing…" over nothing.
_WAITING_STATES = frozenset({'ready', 'leased', 'retry', 'provider_pending', 'provider_running'})
_BLOCKED_RECOVERY = frozenset({'held', 'failed_held', 'cancelled'})


def enabled(uid: str) -> bool:
    return reliability_experiments.enabled(EXPERIMENT, uid)


def card_id(uid: str) -> str:
    return str(uuid5(NAMESPACE_URL, f'v3-pending-audio:{uid}'))


def _number(value: Any) -> Optional[float]:
    return float(value) if type(value) in (int, float) and value > 0 else None


def _waiting(unit: Mapping[str, Any]) -> bool:
    """A unit the queue has yet to transcribe: not held by the allowance, not dead, not parked by recovery."""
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
        start, length = (_number(unit.get(key)) for key in ('capture_at', 'duration_seconds'))
        if start is None or length is None or not _waiting(unit):
            continue
        spans.append((start, start + length, length))
    spans.sort()
    stretches: list[list[float]] = []
    for start, end, length in spans:
        if stretches and start - stretches[-1][1] <= JOIN_GAP_SECONDS:
            last = stretches[-1]
            last[1], last[2] = max(last[1], end), last[2] + length
        else:
            stretches.append([start, end, length])
    for start, end, audio in reversed(stretches):
        if audio >= MIN_AUDIO_SECONDS and now - end >= QUIET_SECONDS:
            return start, end
    return None


def arrived_at(units: Sequence[Mapping[str, Any]], stretch: tuple[float, float]) -> float:
    """Epoch seconds the newest waiting unit of the stretch was queued, never before the audio ended."""
    start, end = stretch
    queued = [
        at
        for unit in units
        if _waiting(unit)
        and start <= (_number(unit.get('capture_at')) or 0.0) <= end
        and (at := _number(unit.get('enqueued_at'))) is not None
    ]
    return max([end, *queued])


def _aware(value: Any) -> Optional[datetime]:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def represented(stretch: tuple[float, float], windows: Sequence[Mapping[str, Any]]) -> bool:
    """True when the owner already has a conversation for this audio: one that covers part of its time, or
    an open one whose last speech is within the conversation gap of it, which the builder will extend.

    A hidden conversation counts: audio the builder files as media or background never gets a card.
    """
    start, end = stretch
    for window in windows:
        if window.get('recording') or window.get('deleted') or window.get('discarded'):
            continue
        began, finished = _aware(window.get('started_at')), _aware(window.get('finished_at'))
        if not began or not finished:
            continue
        reach = JOIN_GAP_SECONDS if window.get('status') == 'in_progress' else 0.0
        if began.timestamp() < end + reach and finished.timestamp() > start - reach:
            return True
    return False


def row(uid: str, stretch: tuple[float, float], arrived: Optional[float] = None) -> dict[str, Any]:
    """The app counts a step's deadline from ``finished_at`` and past it reads "Taking longer than usual".
    Audio that reached the server long after it was recorded has only now begun to wait, so the row ends
    when it arrived."""
    start, end = (datetime.fromtimestamp(value, timezone.utc) for value in (stretch[0], arrived or stretch[1]))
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


def _read_timeout(deadline: Optional[float]) -> float:
    # Home keeps its per-read timeout. Detail shares one deadline across pages and the window lookup.
    if deadline is None:
        return READ_TIMEOUT_SECONDS
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError('Pending audio read budget exhausted')
    return remaining


def _read_units(uid: str, now: datetime, *, deadline: Optional[float] = None) -> list[dict[str, Any]]:
    stage = current_stage()
    if stage not in {'prod', 'dev'}:
        return []
    # Imported here: the scheduler pulls in the queue's Firestore modules, which the route's importers need not load.
    from utils.batch_pipeline.scheduler import owner_key

    store = batch_pipeline_store.FirestoreStore(f'batch_pipeline_{stage}')
    owner, since = owner_key(uid), (now - WINDOW).timestamp()
    units: dict[tuple[Any, ...], dict[str, Any]] = {}
    for _ in range(READ_PAGES):
        page = batch_pipeline_store.recent_pending(
            store.client, store.namespace, owner, since, READ_LIMIT, timeout=_read_timeout(deadline)
        )
        for unit in page:
            # The next page starts at the last capture time, so its first rows repeat this page's last.
            units[(unit.get('capture_at'), unit.get('duration_seconds'), unit.get('enqueued_at'))] = unit
        last = _number(page[-1].get('capture_at')) if page else None
        if len(page) < READ_LIMIT or last is None or last <= since:
            break
        since = last
    return list(units.values())


def _outside_deleted_time(uid: str, units: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    """Sound from a time its owner deleted waits until Support takes that time back: no card promises it."""
    if not units or not (deleted := deleted_intervals(uid, scoped=True)):
        return units
    spans = [(span['start'].timestamp(), span['end'].timestamp()) for span in deleted]
    return [u for u in units if not any(a <= (_number(u.get('capture_at')) or 0.0) < b for a, b in spans)]


def _read_windows(
    uid: str, now: datetime, since: datetime, *, deadline: Optional[float] = None
) -> Sequence[Mapping[str, Any]]:
    def read() -> Sequence[Mapping[str, Any]]:
        return conversations_v3_live.recent_windows(uid, now=now, max_idle=now - since, max_rows=WINDOW_READ_LIMIT)[0]

    # The window read has no deadline of its own, so bound the caller's wait.
    future = conversation_list_executor.submit(contextvars.copy_context().run, read)
    try:
        return cast(Sequence[Mapping[str, Any]], future.result(timeout=_read_timeout(deadline)))
    finally:
        future.cancel()


class CardReadError(Exception):
    """The pending card's presence could not be determined."""


def card(
    uid: str,
    *,
    read_budget: Optional[float] = None,
    now: Optional[datetime] = None,
    read_units=_read_units,
    read_windows=_read_windows,
) -> Optional[dict[str, Any]]:
    """Return None only when there is no waiting stretch or a conversation already has the audio.

    A failed read raises CardReadError so the list can omit the row and detail can ask the app to retry.
    """
    deadline = monotonic() + read_budget if read_budget is not None else None
    now = now or datetime.now(timezone.utc)
    try:
        units = _outside_deleted_time(uid, read_units(uid, now, deadline=deadline))
        # Even an empty stream must finish within the budget before it can justify a 404.
        _read_timeout(deadline)
        stretch = newest_stretch(units, now.timestamp())
        if stretch is None:
            return None
        # The owner's conversations are read only once there is a stretch to place.
        since = datetime.fromtimestamp(stretch[0] - JOIN_GAP_SECONDS, timezone.utc)
        if represented(stretch, read_windows(uid, now, since, deadline=deadline)):
            return None
    except Exception as error:
        logger.warning('event=pending_audio_card outcome=read_failed type=%s', type(error).__name__, exc_info=True)
        raise CardReadError() from error
    return row(uid, stretch, arrived_at(units, stretch))


def serves(uid: str, platform: Optional[str]) -> bool:
    return (platform or '').strip().lower() in PLATFORMS and enabled(uid)
