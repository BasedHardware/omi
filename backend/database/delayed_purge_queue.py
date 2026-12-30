"""Which delayed erasure pass goes next: people in the order of their oldest delete, one job each.

The jobs are the ``post_window`` rows of ``conversation_batch_purge_jobs``. Their schedule only says whether a job
may go now. It is moved by every dispatch, batch and recheck, so it says nothing about how long a job has waited.
The order is ``post_window_started_at``, the time of the delete: the job whose 30th day is nearest goes first.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from google.cloud import firestore

from database import conversation_batch_purge_jobs as jobs
from database._client import get_firestore_client

# Rows read at once, and the most one scan reads.
PAGE_ROWS = 300
SCAN_ROWS = 2000
IN_FLIGHT_ROWS = 500
STARTED, DUE = 'post_window_started_at', 'post_window_due_at'
# What choosing needs. A leader also carries its batch, up to 200 entries.
FIELDS = ('uid', 'post_window', STARTED, DUE, 'lease_until')


def _queue(firestore_client: Any) -> Any:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    return client.collection(jobs.COLLECTION)


def started_rows(*, firestore_client: Any = None) -> list[Any]:
    """Jobs whose run was sent and has not ended, and jobs that wait to be tried again."""
    rows: list[Any] = []
    # Apart, so that no number of failed jobs can push a sent one out of the count of runs.
    for outcomes in ([jobs.DISPATCHED], ['failed', 'artifact_pending', 'busy']):
        query = _queue(firestore_client).where(filter=firestore.FieldFilter('last_outcome', 'in', outcomes))
        rows += query.limit(IN_FLIGHT_ROWS).stream()
    return rows


def leased_rows(now: datetime, *, firestore_client: Any = None) -> list[Any]:
    """Every live run of either pass, also one that a server without the ``dispatched`` mark sent."""
    query = _queue(firestore_client).where(filter=firestore.FieldFilter('lease_until', '>', now))
    return list(query.limit(IN_FLIGHT_ROWS).stream())


def due_count(now: datetime, *, firestore_client: Any = None) -> int:
    query = _queue(firestore_client).where(filter=firestore.FieldFilter(DUE, '<=', now))
    return int(query.count().get()[0][0].value)


def future_start_count(cutoff: datetime, *, firestore_client: Any = None) -> int:
    query = _queue(firestore_client).where(filter=firestore.FieldFilter(STARTED, '>', cutoff))
    count = query.count().get(timeout=3, retry=None)[0][0].value
    # The Firestore SDK can decode a zero count as 0.0.
    if not (type(count) is int or (type(count) is float and count.is_integer())) or count < 0:
        raise ValueError('Invalid future start count')
    return int(count)


def due_rows(now: datetime, *, limit: int, firestore_client: Any = None) -> list[Any]:
    query = _queue(firestore_client).where(filter=firestore.FieldFilter(DUE, '<=', now)).order_by(DUE)
    return list(query.select(FIELDS).limit(limit).stream())


def oldest_rows(
    *, start: datetime | None = None, after: Any = None, limit: int, firestore_client: Any = None
) -> list[Any]:
    """One page in the order of the deletes, due or not, from ``start`` or behind the row ``after``."""
    query = _queue(firestore_client).order_by(STARTED).select(FIELDS)
    if after is not None:
        query = query.start_after(after)
    elif start is not None:
        query = query.start_at({STARTED: start})
    return list(query.limit(limit).stream())


def next_job(uid: str, now: datetime, *, firestore_client: Any = None) -> Any | None:
    """The one job of this owner that may start now, or None.

    None while a run of the owner is live. A saved cursor is continued before anything else of
    the owner starts, also when that means waiting for its retry time. Otherwise the oldest job.
    """
    rows = []
    for snapshot in jobs.owner_rows(uid, firestore_client=firestore_client):
        row = snapshot.to_dict() or {}
        if row.get('post_window') is not True:
            continue
        if jobs.lease_held(row, now=now):
            return None
        rows.append((jobs.delayed_order(row), snapshot.id, snapshot, row))
    leads = [entry for entry in rows if jobs.unfinished(entry[3])]
    ready = [entry for entry in leads or rows if jobs.delayed_due(entry[3], now)]
    return min(ready, key=lambda entry: entry[:2])[2] if ready else None


__all__ = ['due_count', 'due_rows', 'leased_rows', 'next_job', 'oldest_rows', 'started_rows']
