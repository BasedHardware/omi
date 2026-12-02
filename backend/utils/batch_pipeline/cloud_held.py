"""Cloud-held audio the owner can see and choose to process (SCA-6157 C).

Held (``allowance_held``) units are parked behind the monthly allowance and are
not re-offered at the month rollover; they wait for idle capacity (SCA-6157 D).
This module answers the subscription summary and runs the owner's "Process now":
a newest-first release within the current month's remaining allowance.
Released units take the controller's own release transition, so ordinary
admission still decides and charges each one. Units D has already queued in the
BACKLOG lane but no worker has leased are pulled back to their admitted lane
with D's reclaim transition, so they are charged this month instead of their
capture month and never run twice.
"""

from dataclasses import dataclass
import heapq
import logging
import time
from typing import Any

from database import batch_idle_backlog
from database import batch_pipeline_cloud_held as held_reads
from database.batch_pipeline_allowance_hold import OWNERS, STATE, cloud_held_enabled
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from utils.batch_pipeline.scheduler import Scheduler, owner_key

logger = logging.getLogger(__name__)

READ_TIMEOUT_SECONDS = 5.0
# A run releases at most this many units and stops starting new transactions
# after this wall time; the response says ``truncated`` and the app asks again.
MAX_UNITS_PER_RUN = 200
RUN_WALL_SECONDS = 20.0
# A run holds the owner's manual lease; a crashed run frees it after this.
RUN_LEASE_SECONDS = 120.0
# Released seconds are charged only when a worker projects them. Until then a
# second run subtracts them from the remaining allowance, and the summary says
# ``processing``.
PENDING_SECONDS = 900.0
MANUAL_FIELD = 'manual_process'
PENDING_FIELD = 'manual_pending'


class NothingHeld(Exception):
    """No held units for this owner (or that conversation)."""


class BudgetExhausted(Exception):
    """The remaining allowance cannot fit the newest held unit; nothing was released."""


class InProgress(Exception):
    """Another manual run holds this owner's lease."""


class Unavailable(Exception):
    """The allowance or the store could not be read; retry with the same key."""


@dataclass(frozen=True)
class Totals:
    count: int
    seconds: float


def _store():
    from database.batch_pipeline_shadow_hook import shadow_from_env
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    return shadow_from_env(FirestoreStore(f'batch_pipeline_{current_stage()}'))


def _pending_seconds(row: dict, now: float) -> float:
    pending = row.get(PENDING_FIELD) or {}
    if not isinstance(pending, dict) or not isinstance(pending.get('until'), (int, float)) or pending['until'] <= now:
        return 0.0
    seconds = pending.get('seconds')
    return (
        float(seconds) if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds > 0 else 0.0
    )


def summary(uid: str, *, store: Any = None, now: float | None = None) -> dict | None:
    """The subscription's ``cloud_held_audio``; None when nothing is held (the field is omitted).

    One hold-row read for every caller. An owner with a hold row adds one
    COUNT+SUM aggregation read when units are held and, unless a manual run is
    pending, one BACKLOG-lane lookup (SCA-6157 D): units D released from the
    hold count as processing even when nothing is held any more. Only an owner
    who was ever held has a hold row, and D releases only through it.
    """
    if not cloud_held_enabled():
        return None
    store = store or _store()
    now = time.time() if now is None else now
    key = owner_key(uid)
    row = store.run(lambda tx: tx.get(OWNERS, key))
    if not row:
        return None
    count, seconds = 0, 0.0
    if row.get('held_count'):
        count, seconds = held_reads.held_totals(store, key, timeout=READ_TIMEOUT_SECONDS)
    processing = _pending_seconds(row, now) > 0 or batch_idle_backlog.owner_processing(store, key)
    if count <= 0 and not processing:
        return None
    return {'count': max(0, count), 'seconds': int(round(seconds)), 'processing': bool(processing)}


def _budget(uid: str) -> float | None:
    """Remaining managed batch seconds this month; None is unlimited."""
    from utils.stt_cap_dispatch import funded_allowance
    from utils.subscription import TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS

    allowance = funded_allowance(uid, lane='batch', ready_usage_only=True)
    if allowance.reason in TRANSCRIPTION_ALLOWANCE_TRANSIENT_REASONS:
        raise Unavailable('allowance unavailable')
    if not allowance.managed:
        return 0.0
    remaining = allowance.remaining_seconds
    return None if remaining is None else max(0.0, float(remaining))


def _newest_first(row: dict) -> tuple:
    return (row.get('capture_at') or 0, row.get('segment_id') or '')


def _backlog(row: dict) -> bool:
    return row.get('state') == 'ready' and row.get('priority') == held_reads.BACKLOG_PRIORITY


def _ordered(rows: list[dict]) -> list[dict]:
    """Held and BACKLOG-queued units, newest capture first."""
    waiting = [row for row in rows if (row.get('state') == STATE or _backlog(row)) and row.get('segment_id')]
    return sorted(waiting, key=_newest_first, reverse=True)


def process(
    uid: str,
    request_key: str,
    *,
    conversation_id: str | None = None,
    store: Any = None,
    budget_of=_budget,
    clock=time.time,
    monotonic=time.monotonic,
) -> dict:
    """Release the owner's held units newest first while they fit the remaining allowance.

    Units already queued in the BACKLOG lane (not yet leased) are candidates
    too, merged into the same newest-first order, and are pulled back with
    ``Scheduler.reclaim_backlog_in_transaction``. Raises ``NothingHeld`` (404), ``BudgetExhausted`` (402), ``InProgress`` (409)
    or ``Unavailable`` (503). Repeating the last ``request_key`` returns its
    stored result and releases nothing more.
    """
    if not cloud_held_enabled():
        raise NothingHeld()
    store = store or _store()
    key = owner_key(uid)
    started = monotonic()
    now = clock()

    rows: list[dict] | None = None
    queued: list[dict] = []
    try:
        if conversation_id is not None:
            rows = _ordered(held_reads.conversation_rows(store, uid, conversation_id, timeout=READ_TIMEOUT_SECONDS))
            before = Totals(len(rows), sum(held_reads.seconds_of(row.get('duration_seconds')) for row in rows))
        else:
            # D queues only closed-month units; an owner with more than
            # BACKLOG_LIMIT queued gets the newest of the ones read.
            queued = _ordered(held_reads.backlog_rows(store, key, timeout=READ_TIMEOUT_SECONDS))
            count, seconds = held_reads.held_totals(store, key, timeout=READ_TIMEOUT_SECONDS)
            before = Totals(
                count + len(queued),
                seconds + sum(held_reads.seconds_of(row.get('duration_seconds')) for row in queued),
            )
    except Exception as error:
        raise Unavailable('held units unavailable') from error

    def claim(tx):
        row = tx.get(OWNERS, key)
        manual = row.get(MANUAL_FIELD) or {}
        if manual.get('key') == request_key and isinstance(manual.get('result'), dict):
            return 'replay', manual['result'], 0.0
        if manual.get('lease_until', 0) > now and manual.get('key') and not isinstance(manual.get('result'), dict):
            return 'busy', None, 0.0
        if not row or before.count <= 0:
            return 'empty', None, 0.0
        row[MANUAL_FIELD] = {'key': request_key, 'lease_until': now + RUN_LEASE_SECONDS, 'started_at': now}
        tx.put(OWNERS, key, row)
        return 'claimed', None, _pending_seconds(row, now)

    outcome, stored, pending = store.run(claim)
    if outcome == 'replay':
        return stored
    if outcome == 'busy':
        raise InProgress()
    if outcome == 'empty':
        raise NothingHeld()

    released, released_seconds, truncated, lost, blocked = 0, 0.0, False, False, False
    try:
        remaining = budget_of(uid)
    except Exception as error:
        _settle(store, key, request_key, None, 0.0, now)
        if isinstance(error, Unavailable):
            raise
        raise Unavailable('allowance unavailable') from error
    budget = None if remaining is None else max(0.0, remaining - pending)

    def held_pages():
        after = None
        while True:
            page = held_reads.newest_held_page(store, key, after, held_reads.PAGE_SIZE, timeout=READ_TIMEOUT_SECONDS)
            yield from page
            if len(page) < held_reads.PAGE_SIZE:
                return
            after = [page[-1].get('capture_at'), page[-1].get('segment_id')]

    def candidates():
        if rows is not None:
            return iter(rows)
        return heapq.merge(held_pages(), queued, key=_newest_first, reverse=True)

    # A spent allowance pages no held rows; repeated taps cost a count, the
    # owner's BACKLOG read and a claim.
    blocked = budget is not None and budget <= 0
    try:
        for candidate in () if blocked else candidates():
            if released >= MAX_UNITS_PER_RUN or monotonic() - started >= RUN_WALL_SECONDS:
                truncated = True
                break
            seconds = held_reads.seconds_of(candidate.get('duration_seconds'))
            if budget is not None and seconds > budget:
                # Newest first: an older unit never jumps a newer one that did not fit.
                blocked = True
                break
            move = _reclaim_one if _backlog(candidate) else _release_one
            result = move(store, key, candidate['segment_id'], request_key, now)
            if result is None:
                lost = True
                break
            if result:
                released += 1
                released_seconds += seconds
                if budget is not None:
                    budget -= seconds
    except Exception as error:
        logger.warning('event=cloud_held_process outcome=error exception_type=%s', type(error).__name__)
        if not released:
            _settle(store, key, request_key, None, 0.0, now)
            raise Unavailable('store unavailable') from error
        # Units already released are committed; report them and let the app ask again.
        truncated = True

    if not released:
        _settle(store, key, request_key, None, 0.0, now)
        if lost:
            raise InProgress()
        if blocked:
            raise BudgetExhausted()
        raise NothingHeld()
    result = {
        'released_count': released,
        'released_seconds': int(round(released_seconds)),
        'left_count': max(0, before.count - released),
        'left_seconds': int(round(max(0.0, before.seconds - released_seconds))),
        'remaining_seconds': None if budget is None else int(budget),
        'truncated': truncated or lost,
    }
    _settle(store, key, request_key, result, released_seconds, now)
    logger.info(
        'event=cloud_held_process outcome=released units=%s scope=%s truncated=%s',
        released,
        'conversation' if conversation_id is not None else 'owner',
        result['truncated'],
    )
    return result


def _release_one(store: Any, key: str, segment: str, request_key: str, now: float) -> bool | None:
    """The controller's release transition for one unit under this run's lease.

    None: the run lost its lease. False: the unit is no longer held (released,
    erased or re-parked elsewhere) or its recording's privacy changed.
    """

    def release(tx):
        row = tx.get(OWNERS, key)
        job = tx.get('jobs', segment)
        if (row.get(MANUAL_FIELD) or {}).get('key') != request_key:
            return None
        if job.get('state') != STATE or job.get('owner_key') != key:
            return False
        job['allowance_manual_release_at'] = now
        Scheduler.release_allowance_in_transaction(tx, job, now)
        row['held_count'] = max(0, row.get('held_count', 0) - 1)
        row['active'] = row['held_count'] > 0
        tx.put(OWNERS, key, row)
        return True

    try:
        return store.run(release)
    except BatchPrivacyBlocked:
        # The controller's revoke path retires a unit whose recording changed privacy.
        return False


def _reclaim_one(store: Any, key: str, segment: str, request_key: str, now: float) -> bool | None:
    """D's reclaim transition for one BACKLOG-queued unit under this run's lease.

    None: the run lost its lease. False: a worker leased it, D promoted it, or
    it left the lane; the unit is not touched, so it never runs twice.
    """

    def reclaim(tx):
        row = tx.get(OWNERS, key)
        job = tx.get('jobs', segment)
        if (row.get(MANUAL_FIELD) or {}).get('key') != request_key:
            return None
        if job.get('owner_key') != key:
            return False
        # The helper writes the job only when it reclaims it.
        return Scheduler.reclaim_backlog_in_transaction(tx, dict(job, allowance_manual_release_at=now), now)

    return store.run(reclaim)


def _settle(store: Any, key: str, request_key: str, result: dict | None, seconds: float, now: float) -> None:
    """End this run's lease. A stored result makes the key replayable; released seconds stay pending."""

    def settle(tx):
        row = tx.get(OWNERS, key)
        manual = row.get(MANUAL_FIELD) or {}
        if manual.get('key') != request_key:
            return
        if result is None:
            row[MANUAL_FIELD] = {'key': '', 'lease_until': 0.0}
        else:
            row[MANUAL_FIELD] = {'key': request_key, 'lease_until': 0.0, 'result': result, 'finished_at': now}
        if seconds > 0:
            row[PENDING_FIELD] = {'seconds': _pending_seconds(row, now) + seconds, 'until': now + PENDING_SECONDS}
        tx.put(OWNERS, key, row)

    try:
        store.run(settle)
    except Exception as error:
        # The lease expires on its own; the released units are already committed.
        logger.warning('event=cloud_held_process outcome=settle_failed exception_type=%s', type(error).__name__)
