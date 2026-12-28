"""Choose the delayed erasure runs one reconciler pass starts, and measure how late the oldest one is.

Few runs go at once, and none starts while a user's own delete is waiting or answers are slow. The limits and
their reasons: docs/runbooks/conversation-purge-coalescing.md, "Delayed pass".
"""

import logging
import random
import statistics
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Iterator

from config.conversation_purge_switches import delayed_max_running, delayed_starts_per_pass
from database import conversation_batch_purge_jobs as jobs
from database import delayed_purge_queue as queue
from database.legal_holds import LegalHoldActive, LegalHoldAuthorityUnavailable, assert_account_deletion_permitted
from database.privacy_check_metrics import observe_post_window_future_starts, observe_post_window_overdue

logger = logging.getLogger(__name__)

# A delete whose first run has not begun this long after it was accepted: its queue is behind.
DELETE_WAIT_LIMIT = timedelta(minutes=10)
# Half of the 1.0 s after which a read made for a person is given up (chat_context_reads.ACTIVITY_READ_SECONDS,
# rollout_cohorts.SERVING_READ_TIMEOUT_SECONDS): it brakes before answers lose their data.
SLOW_READ_SECONDS = 0.5
# A live run renews its lease with every step. The longest healthy gap is under a minute: two listings and two
# tombstone reads for each of up to 201 conversations, or a wait of 30 s for the account gate. Only the Postgres
# copy of a very heavy owner may take longer; nobody else starts until it is done.
SLOW_STEP = timedelta(minutes=2)
# Owners of whom nothing can start (a saved cursor waits for its retry) that one pass looks at.
BLOCKED_OWNERS = 20


_future_start_lock = threading.Lock()
_next_future_start_check = 0.0


def _measure_future_starts(now: datetime) -> None:
    """At most 144 aggregate queries per day per replica, including failed attempts."""
    global _next_future_start_check
    with _future_start_lock:
        tick = time.monotonic()
        if tick < _next_future_start_check:
            return
        _next_future_start_check = tick + 600
    try:
        observe_post_window_future_starts(queue.future_start_count(now + timedelta(minutes=10)))
    except Exception as error:  # noqa: BLE001 - a missing observation must never prevent dispatch
        logger.warning('delayed erasure future start count unavailable error_type=%s', type(error).__name__)


def deletes_are_waiting(first_pass: list[Any], erasures: list[Any], *, page: int, now: datetime) -> bool:
    """Whether the deletes people asked for are behind, from the rows this pass has already read."""
    # Source checks have a separate allowance and do not fill the foreground page.
    first = (snapshot.to_dict() or {} for snapshot in first_pass)
    rows = [row for row in first if 'source_due' not in row and 'release_due' not in row]
    if len(rows) >= page and any(row.get('last_outcome') != 'held' for row in rows):
        return True  # More of them than one pass sends. A page of people under a hold is no queue.
    for row in [*rows, *(snapshot.to_dict() or {} for snapshot in erasures)]:
        # One that ran and then failed, runs now, or is under a hold, says nothing about the queue.
        asked = row.get('accepted_at') or row.get('armed_at')
        begun = row.get('last_outcome') or jobs.lease_held(row, now=now)
        if not begun and isinstance(asked, datetime) and asked <= now - DELETE_WAIT_LIMIT:
            return True
    return False


def reads_are_slow(seconds: list[float]) -> bool:
    """Whether this pass's own reads show that Firestore, or this process, answers slowly.

    The middle one counts, so a first connection or one long count does not brake alone.
    """
    return bool(seconds) and statistics.median(seconds) >= SLOW_READ_SECONDS


def _step_is_slow(row: dict[str, Any], now: datetime) -> bool:
    """Whether a live run saved its last step long ago. A dead one counts until its lease ends."""
    renewed = row['lease_until'] - timedelta(seconds=jobs.LEASE_SECONDS)
    return now - renewed >= SLOW_STEP


def _scan(now: datetime) -> Iterator[Any]:
    """Delayed jobs, oldest delete first, read only as far as the caller needs them."""
    if queue.due_count(now) <= queue.SCAN_ROWS:
        yield from sorted(
            queue.due_rows(now, limit=queue.SCAN_ROWS),
            key=lambda row: (jobs.delayed_order(row.to_dict() or {}), row.id),
        )
        return
    first = queue.oldest_rows(limit=1)
    oldest = jobs.delayed_order(first[0].to_dict() or {}) if first else now
    # The oldest rows can all be ones that cannot go, such as those of people under a hold. The second look starts
    # at a random time, so that these never hide everyone behind them. No state has to survive the pass.
    for start in (oldest, oldest + (now - oldest) * random.random()):
        after = None
        for _ in range(0, queue.SCAN_ROWS, queue.PAGE_ROWS):
            rows = queue.oldest_rows(start=start, after=after, limit=queue.PAGE_ROWS)
            yield from rows
            if len(rows) < queue.PAGE_ROWS:
                return
            after = rows[-1]


def choose(now: datetime, *, braked: bool) -> tuple[list[Any], dict[str, int]]:
    """The jobs to dispatch now, at most one per owner, and counts for the log."""
    begun: dict[str, dict[str, Any]] = {}
    running, settled = 0, set[str]()  # Owners of whom nothing else may start.
    for snapshot in [*queue.started_rows(), *queue.leased_rows(now)]:
        row = snapshot.to_dict() or {}
        slot = jobs.delayed_slot(row)
        if snapshot.id in begun or row.get('post_window') is not True or (slot is not None and slot > now):
            continue  # The first pass, or a job that was deleted again and waits for its new slot.
        begun[snapshot.id] = row
        waiting = not jobs.delayed_due(row, now)
        live = jobs.lease_held(row, now=now) or (waiting and row.get('last_outcome') == jobs.DISPATCHED)
        # Without either its task or its worker is gone, or it is time to try again: it is chosen like any other.
        running += live
        braked = braked or (jobs.lease_held(row, now=now) and _step_is_slow(row, now))
        if live or (waiting and jobs.unfinished(row)):
            settled.add(str(row.get('uid')))
    free = 0 if braked else min(delayed_starts_per_pass(), delayed_max_running() - running)
    chosen: list[Any] = []
    blocked = 0
    overdue: float | None = None
    permitted: dict[str, bool] = {}
    unchecked = False

    def may_erase(uid: str) -> bool:
        nonlocal unchecked
        if uid not in permitted:
            try:
                assert_account_deletion_permitted(uid)
                permitted[uid] = True
            except LegalHoldActive:
                permitted[uid] = False
            except LegalHoldAuthorityUnavailable as error:
                logger.warning('delayed erasure waits for the hold check error_type=%s', type(error).__name__)
                permitted[uid] = False
                unchecked = True
        return permitted[uid]

    for row in sorted(begun.values(), key=jobs.delayed_order):
        if may_erase(str(row.get('uid'))):
            overdue = (now - (jobs.delayed_slot(row) or now)).total_seconds()
            break
    measured = False
    for snapshot in _scan(now):
        row = snapshot.to_dict() or {}
        uid, slot = str(row.get('uid')), jobs.delayed_slot(row)
        if slot is not None and slot > now:
            continue
        looking = len(chosen) < free and blocked < BLOCKED_OWNERS
        if not measured and may_erase(uid):
            measured = True
            overdue = max(overdue or 0.0, (now - (slot or now)).total_seconds())
        if looking and uid not in settled and jobs.delayed_due(row, now) and may_erase(uid):
            settled.add(uid)
            job = queue.next_job(uid, now)
            if job is None:
                blocked += 1
            else:
                chosen.append(job)
        if measured and (len(chosen) >= free or blocked >= BLOCKED_OWNERS):
            break
    if not unchecked:  # Otherwise the oldest may be one that nobody could check. The alert knows an age that got old.
        observe_post_window_overdue(overdue or 0.0)
    _measure_future_starts(now)
    return chosen, {'delayed_running': running, 'delayed_braked': int(braked)}
