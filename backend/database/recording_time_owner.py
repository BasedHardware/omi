"""Does any other recording of one phone session hold a span of time? Reads inside the caller's snapshot (SCA-9435).

A copy saved outside its recording's own times could hold audio of a neighbor, or of a recording its owner deleted.
Deletion leaves only a small record, without an end time, so anything it cannot exclude counts as a yes.
"""

from datetime import datetime, timedelta, timezone

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter

from database.conversation_tombstones import COLLECTION
from database.firestore_index_registry import SYNC_RECORDING_LINEAGE_QUERY

MAX_DELETIONS = 64
CLOCK = timedelta(minutes=5)
# Records written before 2026-12-23 carry only a creation time. It trailed the start by 28 minutes at most in the
# sample behind the lost-device match, which allows an hour for the same reason.
CREATED_AFTER_START = timedelta(hours=1)


def _options(view):
    return dict(transaction=view.transaction, timeout=view.read_budget.timeout(2), retry=None)


def _session_recordings(client, uid, session_id, start, end, options) -> list[str]:
    """Ids of the session's recordings that touch [start, end], including ones merged into another."""
    query = SYNC_RECORDING_LINEAGE_QUERY.build(
        client.collection('users').document(uid).collection('conversations'),
        dict(recording_origin_id=session_id, started_before=end, finished_after=start),
        field_filter_factory=FieldFilter,
    )
    query = query.order_by('started_at', direction=firestore.Query.DESCENDING)
    query = query.order_by('finished_at', direction=firestore.Query.DESCENDING)
    return [doc.id for doc in query.select(['deleted']).limit(2).stream(**options)]


def _deletions(client, uid, since, options) -> list[dict]:
    query = client.collection('users').document(uid).collection(COLLECTION)
    query = query.where(filter=FieldFilter('deleted_at', '>=', since)).select(
        ['started_at', 'created_at', 'has_merged_sources']
    )
    return [doc.to_dict() or {} for doc in query.limit(MAX_DELETIONS + 1).stream(**options)]


def _may_overlap(deletion, since, end) -> bool:
    # A merged recording's own start says nothing about the ones merged into it.
    if deletion.get('has_merged_sources'):
        return True
    started, created = deletion.get('started_at'), deletion.get('created_at')
    known, slack = (started, CLOCK) if started is not None else (created, CREATED_AFTER_START)
    if not isinstance(known, datetime) or known.utcoffset() is None:
        return True
    return since - CLOCK <= known <= end + slack


def span(files) -> tuple[float, float]:
    """The first and last second of an upload."""
    return (
        min(entry['capture_start'] for entry in files),
        max(entry['capture_start'] + entry['sample_count'] / entry['sample_rate'] for entry in files),
    )


def held_by_another(view, uid, conversation_id, session_id, files, *, since: float) -> bool:
    """Whether a recording other than ``conversation_id`` holds, or may have held, any of this upload's time.

    A session's recordings follow one another, so a deleted one that held this time started after ``since``, the end
    of the last recording known to come before it.
    """
    after, first, last = (datetime.fromtimestamp(t, timezone.utc) for t in (since, *span(files)))
    if any(
        other != conversation_id
        for other in _session_recordings(view.client, uid, session_id, first, last, _options(view))
    ):
        return True
    deletions = _deletions(view.client, uid, min(after, first), _options(view))
    return len(deletions) > MAX_DELETIONS or any(_may_overlap(row, after, last) for row in deletions)
