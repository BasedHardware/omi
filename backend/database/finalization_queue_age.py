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


def oldest_queued_age_seconds(jobs_collection: Any, now: datetime) -> float:
    """Walk the queue oldest first, in growing pages, to the first job that is not a scheduled wait.

    Reads one row when the head is ordinary work. At the cap it returns the age of the last row read: every job
    not yet seen is younger, so the number can be too high but never hides an older job.
    """
    query = FINALIZATION_OLDEST_NONTERMINAL_QUERY.build(
        jobs_collection, {'status': 'queued'}, field_filter_factory=FieldFilter
    ).order_by('created_at')
    page_size, read, age = 1, 0, 0.0
    while True:
        snapshots = list(query.limit(page_size).stream())
        for snapshot in snapshots:
            job = snapshot.to_dict() or {}
            created_at = parse_timestamp(job.get('created_at'))
            if created_at is not None:
                age = max(0.0, (now - created_at).total_seconds())
            if not is_scheduled_archive_wait(job, now):
                return age
        read += len(snapshots)
        if len(snapshots) < page_size:
            return 0.0
        if read >= QUEUE_AGE_READ_CAP:
            return age
        query = query.start_after(snapshots[-1])
        page_size = min(page_size * 10, QUEUE_AGE_READ_CAP - read)


def archive_wait_stock(jobs_collection: Any, now: datetime) -> dict[str, float | int]:
    """Count queued waits, overdue ones included, and the longest wait. Both are lower bounds at the cap.

    Two equalities without an order need no composite index: Firestore merges the automatic field indexes.
    """
    query = (
        jobs_collection.where(filter=FieldFilter('status', '==', 'queued'))
        .where(filter=FieldFilter('last_failure_code', '==', LIVE_ARCHIVE_UNCOMMITTED))
        .limit(QUEUE_AGE_READ_CAP)
    )
    started = [at for snapshot in query.stream() if (at := _wait_started_at(snapshot.to_dict() or {})) is not None]
    return {
        'archive_waits': len(started),
        'oldest_archive_wait_age_seconds': max(0.0, (now - min(started)).total_seconds()) if started else 0.0,
    }
