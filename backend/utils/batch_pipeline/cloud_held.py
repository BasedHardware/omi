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

from collections import OrderedDict
from dataclasses import dataclass
import heapq
import logging
from threading import Lock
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
# The summary's BACKLOG lookup (one limit(1) query) is remembered per owner on
# this instance for a minute. Implicit state: a process-local display cache.
# It only colours ``processing`` on the subscription card, may be up to this
# old, is bounded by size, and is never read by ``process``.
BACKLOG_CACHE_SECONDS = 60.0
BACKLOG_CACHE_SIZE = 4096
_backlog_seen: 'OrderedDict[str, tuple[float, bool]]' = OrderedDict()
_backlog_lock = Lock()
# A unit whose recording's privacy changed mid-run went to the erasure quarantine.
RETIRED = 'retired'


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


def _in_flight(row: dict, now: float) -> bool:
    """A manual run holds this owner's lease and has not stored its result."""
    manual = row.get(MANUAL_FIELD) or {}
    return bool(manual.get('key')) and not isinstance(manual.get('result'), dict) and manual.get('lease_until', 0) > now


def _forget_backlog(key: str) -> None:
    with _backlog_lock:
        _backlog_seen.pop(key, None)


def _backlog_processing(store: Any, key: str) -> bool:
    """D's ready-or-leased BACKLOG lookup, remembered for ``BACKLOG_CACHE_SECONDS`` on this instance."""
    clock = time.monotonic()
    with _backlog_lock:
        hit = _backlog_seen.get(key)
        if hit is not None and hit[0] > clock:
            _backlog_seen.move_to_end(key)
            return hit[1]
    value = bool(batch_idle_backlog.owner_processing(store, key))
    with _backlog_lock:
        _backlog_seen[key] = (clock + BACKLOG_CACHE_SECONDS, value)
        _backlog_seen.move_to_end(key)
        while len(_backlog_seen) > BACKLOG_CACHE_SIZE:
            _backlog_seen.popitem(last=False)
    return value


def summary(uid: str, *, store: Any = None, now: float | None = None) -> dict | None:
    """The subscription's ``cloud_held_audio``; None when nothing is held or processing (the field is omitted).

    Reads per call: one hold-row read for every phone-first caller; an owner
    with held units adds one COUNT+SUM aggregation. ``processing`` is answered
    from the hold row while a manual run is in flight or pending; otherwise D's
    BACKLOG lookup runs, at most once a minute per owner on this instance. Only
    an owner who was ever held has a hold row, and D releases only through it.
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
    processing = _pending_seconds(row, now) > 0 or _in_flight(row, now) or _backlog_processing(store, key)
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


def _pages(read, store: Any, key: str):
    """Walk one newest-first paged read to its end."""
    after = None
    while True:
        page = read(store, key, after, held_reads.PAGE_SIZE, timeout=READ_TIMEOUT_SECONDS)
        yield from page
        if len(page) < held_reads.PAGE_SIZE:
            return
        after = [page[-1].get('capture_at'), page[-1].get('segment_id')]


def _seconds(rows: list[dict]) -> float:
    return sum(held_reads.seconds_of(row.get('duration_seconds')) for row in rows)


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
    ``Scheduler.reclaim_backlog_in_transaction``. ``left_*`` count held units
    only, as the summary does. Raises ``NothingHeld`` (404), ``BudgetExhausted``
    (402), ``InProgress`` (409) or ``Unavailable`` (503). The last
    ``request_key``'s stored result is replayed before any query runs.
    """
    if not cloud_held_enabled():
        raise NothingHeld()
    store = store or _store()
    key = owner_key(uid)
    started = monotonic()
    now = clock()

    def claim(tx):
        row = tx.get(OWNERS, key)
        if not row:
            return 'empty', None, 0.0, 0
        manual = row.get(MANUAL_FIELD) or {}
        if manual.get('key') == request_key and isinstance(manual.get('result'), dict):
            return 'replay', manual['result'], 0.0, 0
        if _in_flight(row, now):
            return 'busy', None, 0.0, 0
        row[MANUAL_FIELD] = {'key': request_key, 'lease_until': now + RUN_LEASE_SECONDS, 'started_at': now}
        tx.put(OWNERS, key, row)
        return 'claimed', None, _pending_seconds(row, now), row.get('held_count') or 0

    outcome, stored, pending, held_count = store.run(claim)
    if outcome == 'replay':
        return stored
    if outcome == 'busy':
        raise InProgress()
    if outcome == 'empty':
        raise NothingHeld()

    overflow = False
    held_rows: list[dict] = []
    queued_rows: list[dict] = []
    try:
        if conversation_id is not None:
            held_rows = held_reads.conversation_held(store, uid, conversation_id, timeout=READ_TIMEOUT_SECONDS)
            queued_rows = held_reads.conversation_backlog(store, uid, conversation_id, timeout=READ_TIMEOUT_SECONDS)
            overflow = (
                len(held_rows) > held_reads.CONVERSATION_LIMIT or len(queued_rows) > held_reads.CONVERSATION_LIMIT
            )
            held_rows = held_rows[: held_reads.CONVERSATION_LIMIT]
            queued_rows = queued_rows[: held_reads.CONVERSATION_LIMIT]
            before = Totals(len(held_rows), _seconds(held_rows))
            anything = bool(held_rows or queued_rows)
        else:
            before = Totals(0, 0.0)
            if held_count:
                before = Totals(*held_reads.held_totals(store, key, timeout=READ_TIMEOUT_SECONDS))
            # Nothing held: one limit(1) peek decides whether D queued anything.
            anything = before.count > 0 or bool(
                held_reads.newest_backlog_page(store, key, None, 1, timeout=READ_TIMEOUT_SECONDS)
            )
        if not anything:
            raise NothingHeld()
        remaining = budget_of(uid)
    except (NothingHeld, Unavailable):
        _settle(store, key, request_key, None, 0.0, now)
        raise
    except Exception as error:
        _settle(store, key, request_key, None, 0.0, now)
        raise Unavailable('held units unavailable') from error
    budget = None if remaining is None else max(0.0, remaining - pending)

    def candidates():
        if conversation_id is not None:
            return heapq.merge(held_rows, queued_rows, key=_newest_first, reverse=True)
        return heapq.merge(
            _pages(held_reads.newest_held_page, store, key),
            _pages(held_reads.newest_backlog_page, store, key),
            key=_newest_first,
            reverse=True,
        )

    released, released_seconds, truncated, lost = 0, 0.0, False, False
    held_released, held_released_seconds, held_retired, held_retired_seconds = 0, 0.0, 0, 0.0
    # A spent allowance pages no rows; repeated taps cost the claim, a count
    # (or a one-row peek) and the allowance read, and the route is rate limited.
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
            queued = _backlog(candidate)
            result = (_reclaim_one if queued else _release_one)(store, key, candidate['segment_id'], request_key, now)
            if result is None:
                lost = True
                break
            if result == RETIRED:
                if not queued:
                    held_retired += 1
                    held_retired_seconds += seconds
                continue
            if result:
                released += 1
                released_seconds += seconds
                if not queued:
                    held_released += 1
                    held_released_seconds += seconds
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
        'left_count': max(0, before.count - held_released - held_retired),
        'left_seconds': int(round(max(0.0, before.seconds - held_released_seconds - held_retired_seconds))),
        'remaining_seconds': None if budget is None else int(budget),
        'truncated': truncated or lost or overflow,
    }
    _settle(store, key, request_key, result, released_seconds, now)
    logger.info(
        'event=cloud_held_process outcome=released units=%s retired=%s scope=%s truncated=%s',
        released,
        held_retired,
        'conversation' if conversation_id is not None else 'owner',
        result['truncated'],
    )
    return result


def _retire(store: Any, key: str, segment: str, now: float, *, held: bool) -> bool:
    """Hand a privacy-blocked unit to the erasure-owned quarantine, as the controller's revoke path does.

    Only a unit the fence actually quarantined leaves the hold count; a held
    unit decrements it, a BACKLOG unit was already counted out by D.
    """
    if not store.quarantine_fenced(segment, now):
        return False
    if held:

        def retire(tx):
            row = tx.get(OWNERS, key)
            if row:
                row['held_count'] = max(0, row.get('held_count', 0) - 1)
                row['active'] = row['held_count'] > 0
                tx.put(OWNERS, key, row)

        store.run(retire)
    return True


def _release_one(store: Any, key: str, segment: str, request_key: str, now: float) -> bool | str | None:
    """The controller's release transition for one unit under this run's lease.

    None: the run lost its lease. False: the unit is no longer held (released,
    erased or re-parked elsewhere). ``RETIRED``: its recording's privacy changed
    and the erasure quarantine took it.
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
        return RETIRED if _retire(store, key, segment, now, held=True) else False


def _reclaim_one(store: Any, key: str, segment: str, request_key: str, now: float) -> bool | str | None:
    """D's reclaim transition for one BACKLOG-queued unit under this run's lease.

    None: the run lost its lease. False: a worker leased it, D promoted it, or
    it left the lane; the unit is not touched, so it never runs twice.
    ``RETIRED``: its recording's privacy changed and the erasure quarantine took it.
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

    try:
        return store.run(reclaim)
    except BatchPrivacyBlocked:
        return RETIRED if _retire(store, key, segment, now, held=False) else False


def _settle(store: Any, key: str, request_key: str, result: dict | None, seconds: float, now: float) -> None:
    """End this run's lease. A stored result makes the key replayable; released seconds stay pending."""
    _forget_backlog(key)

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
