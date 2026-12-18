"""Age of the oldest unfinished finalization job, leaving out healthy waits for missing audio.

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
# A recheck finds the archive still open within seconds and gives its lease back.
ARCHIVE_RECHECK_LEASE_LIMIT = timedelta(minutes=2)
# Rows read per status.
QUEUE_AGE_READ_CAP = 1000


def _wait_started_at(job: Mapping[str, Any]) -> datetime | None:
    if job.get('last_failure_code') != LIVE_ARCHIVE_UNCOMMITTED:
        return None
    return parse_timestamp(job.get('live_archive_wait_started_at'))


def is_scheduled_archive_wait(job: Mapping[str, Any], now: datetime) -> bool:
    """True while a missing-audio wait is really being rechecked.

    A recheck in progress counts as healthy only while its lease is fresh, so a worker that hangs or dies with the
    lease stops hiding the job. Between rechecks, ``reconcile_after_at`` holds the next one, but the reconciler also
    moves it when a dispatch is never claimed. ``leased_at`` proves that a worker looked within the longest recheck
    interval.
    """
    if _wait_started_at(job) is None:
        return False
    checked = parse_timestamp(job.get('leased_at'))
    if checked is None:
        return False
    if job.get('status') == 'leased':
        return now <= checked + ARCHIVE_RECHECK_LEASE_LIMIT
    due = parse_timestamp(job.get('reconcile_after_at'))
    return due is not None and now <= min(due, checked + LIVE_ARCHIVE_IDLE_RECHECK_INTERVAL) + ARCHIVE_RECHECK_GRACE


def _age_seconds(since: datetime | None, now: datetime) -> float:
    return max(0.0, (now - since).total_seconds()) if since is not None else 0.0


def _walk(jobs_collection: Any, status: str, now: datetime) -> tuple[float, float]:
    """Walk one status oldest first, in growing pages, to the first job that is not a scheduled wait.

    Returns that job's age and the longest wait among the rows read. Reads one row when the head is ordinary work.
    At the cap the age is that of the last row read: every job not yet seen is younger, so it can be too high but
    never hides an older job.
    """
    query = FINALIZATION_OLDEST_NONTERMINAL_QUERY.build(
        jobs_collection, {'status': status}, field_filter_factory=FieldFilter
    ).order_by('created_at')
    page_size, read, age, longest_wait = 1, 0, 0.0, 0.0
    while True:
        snapshots = list(query.limit(page_size).stream())
        for snapshot in snapshots:
            job = snapshot.to_dict() or {}
            created_at = parse_timestamp(job.get('created_at'))
            if created_at is not None:
                age = _age_seconds(created_at, now)
            longest_wait = max(longest_wait, _age_seconds(_wait_started_at(job), now))
            if not is_scheduled_archive_wait(job, now):
                return age, longest_wait
        read += len(snapshots)
        if len(snapshots) < page_size:
            return 0.0, longest_wait
        if read >= QUEUE_AGE_READ_CAP:
            return age, longest_wait
        query = query.start_after(snapshots[-1])
        page_size = min(page_size * 10, QUEUE_AGE_READ_CAP - read)


def queue_ages(jobs_collection: Any, now: datetime) -> dict[str, float | int]:
    """Age of the oldest queued or leased job that is not a scheduled wait, and the size of the waits.

    The longest wait comes from the rows the walk reads. A wait behind the first ordinary job is not read, but it is
    younger than that job. The count is a server-side COUNT of queued waits, overdue ones included. Two equalities
    need no composite index: Firestore merges the automatic field indexes.
    """
    walks = [_walk(jobs_collection, status, now) for status in ('queued', 'leased')]
    waits = (
        jobs_collection.where(filter=FieldFilter('status', '==', 'queued'))
        .where(filter=FieldFilter('last_failure_code', '==', LIVE_ARCHIVE_UNCOMMITTED))
        .count()
        .get()
    )
    return {
        'oldest_nonterminal_age_seconds': max(age for age, _wait in walks),
        'archive_waits': int(waits[0][0].value),
        'oldest_archive_wait_age_seconds': max(wait for _age, wait in walks),
    }
