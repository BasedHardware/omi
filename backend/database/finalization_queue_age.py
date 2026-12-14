"""Age of the oldest queued finalization job, leaving out healthy waits for missing audio.

A finished recording whose archive is still open stays ``queued`` by design, for days if its audio never comes.
Counting it would hide a really stuck job behind it. Lives beside the jobs ledger so the ledger module stays
within its line budget.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Mapping

from google.cloud.firestore_v1 import FieldFilter

from database.conversation_finalization_schema import LIVE_ARCHIVE_IDLE_RECHECK_INTERVAL, LIVE_ARCHIVE_UNCOMMITTED
from database.conversation_finalization_values import parse_timestamp
from database.firestore_index_registry import FINALIZATION_OLDEST_NONTERMINAL_QUERY

# Covers a reconcile pass, a slow task queue and one lost task.
ARCHIVE_RECHECK_GRACE = timedelta(minutes=15)
QUEUE_AGE_READ_CAP = 1000
WALK_INTERVAL = timedelta(minutes=1)
STOCK_INTERVAL = timedelta(minutes=5)


def _wait_started_at(job: Mapping[str, Any]) -> datetime | None:
    if job.get('last_failure_code') != LIVE_ARCHIVE_UNCOMMITTED:
        return None
    return parse_timestamp(job.get('live_archive_wait_started_at'))


def is_scheduled_archive_wait(job: Mapping[str, Any], now: datetime) -> bool:
    """True while a missing-audio wait is really being rechecked.

    ``reconcile_after_at`` holds the next recheck, but the reconciler also moves it when a dispatch is never
    claimed. ``leased_at`` proves that a worker looked within the longest recheck interval.
    """
    if _wait_started_at(job) is None:
        return False
    due = parse_timestamp(job.get('reconcile_after_at'))
    checked = parse_timestamp(job.get('leased_at'))
    if due is None or checked is None:
        return False
    return now <= min(due, checked + LIVE_ARCHIVE_IDLE_RECHECK_INTERVAL) + ARCHIVE_RECHECK_GRACE


def _age_seconds(since: datetime | None, now: datetime) -> float:
    return max(0.0, (now - since).total_seconds()) if since is not None else 0.0


def _walk_past_waits(query: Any, head: Any, now: datetime) -> datetime | None:
    """Return ``created_at`` of the first job behind ``head`` that is not a scheduled wait, or None without one.

    At the cap it returns the last row read: every job not yet seen is younger, so the age can be too high but
    never hides an older job.
    """
    last, created_at, page_size, read = head, None, 10, 1
    while True:
        snapshots = list(query.start_after(last).limit(page_size).stream())
        for snapshot in snapshots:
            job = snapshot.to_dict() or {}
            created_at = parse_timestamp(job.get('created_at')) or created_at
            if not is_scheduled_archive_wait(job, now):
                return created_at
        read += len(snapshots)
        if len(snapshots) < page_size:
            return None
        if read >= QUEUE_AGE_READ_CAP:
            return created_at
        last = snapshots[-1]
        page_size = min(page_size * 10, QUEUE_AGE_READ_CAP - read)


class QueueAges:
    """One process's queue reads. Only timestamps are kept between runs, so a reused age keeps growing.

    The reconcile lease moves between processes. A process without a recent read of its own always reads, so it
    never publishes another holder's number or an empty start value.
    """

    def __init__(self) -> None:
        self._walk: tuple[datetime, datetime | None] | None = None
        self._stock: tuple[datetime, int, datetime | None] | None = None

    def oldest_queued_age_seconds(self, jobs_collection: Any, now: datetime) -> float:
        """Age of the oldest queued job that is not a scheduled wait.

        Every run reads the oldest row. If that is ordinary work, its age is exact. Only behind a scheduled wait
        does the read walk on, at most once per ``WALK_INTERVAL``. A reused walk can be wrong for that long: a job
        that has finished since still counts, and a job that became the oldest since is not seen yet.
        """
        query = FINALIZATION_OLDEST_NONTERMINAL_QUERY.build(
            jobs_collection, {'status': 'queued'}, field_filter_factory=FieldFilter
        ).order_by('created_at')
        head = next(iter(query.limit(1).stream()), None)
        if head is None:
            return 0.0
        job = head.to_dict() or {}
        if not is_scheduled_archive_wait(job, now):
            return _age_seconds(parse_timestamp(job.get('created_at')), now)
        if self._walk is None or not timedelta(0) <= now - self._walk[0] < WALK_INTERVAL:
            self._walk = (now, _walk_past_waits(query, head, now))
        return _age_seconds(self._walk[1], now)

    def archive_wait_stock(self, jobs_collection: Any, now: datetime) -> dict[str, float | int]:
        """Count queued waits, overdue ones included, and the longest wait; read once per ``STOCK_INTERVAL``.

        Both are lower bounds at the cap. Two equalities without an order need no composite index: Firestore
        merges the automatic field indexes.
        """
        if self._stock is None or not timedelta(0) <= now - self._stock[0] < STOCK_INTERVAL:
            query = (
                jobs_collection.where(filter=FieldFilter('status', '==', 'queued'))
                .where(filter=FieldFilter('last_failure_code', '==', LIVE_ARCHIVE_UNCOMMITTED))
                .limit(QUEUE_AGE_READ_CAP)
            )
            started = [at for row in query.stream() if (at := _wait_started_at(row.to_dict() or {})) is not None]
            self._stock = (now, len(started), min(started, default=None))
        _read_at, count, oldest = self._stock
        return {'archive_waits': count, 'oldest_archive_wait_age_seconds': _age_seconds(oldest, now)}
