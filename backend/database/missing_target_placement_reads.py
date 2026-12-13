"""Bounded metadata reads behind missing-target placement: nearby deletions, rows in the unit's time, neighbours.

No transcript or title is read. Each read is one indexed query with a small limit.
A full page of deletions or rows answers ``None`` ("cannot rule out"), so the caller keeps the unit held.
"""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

TOMBSTONE_PAGE = 32
ROW_PAGE = 64
# A day of an owner's conversations; more than this in the window holds the unit.
CREATED_PAGE = 128
# Committed units within NEIGHBOUR_REACH_SECONDS on either side of the unit; a full page only shortens its chain.
NEIGHBOUR_PAGE = 64
NEIGHBOUR_FIELDS = [
    'segment_id',
    'capture_at',
    'duration_seconds',
    'recovery_state',
    'projection_binding.target_conversation_id',
    'result.outcome',
]
ROW_FIELDS = [
    'started_at',
    'finished_at',
    'deleted',
    'sync_merged_into',
    'has_content',
    'source',
    'client_device_id',
    'recovery_run_id',
    # What a user's edit leaves (guard.user_edited): placement never joins such a row, so it is not this run's to grow.
    'user_title',
    'starred',
    'folder_user_set',
    'sync_relevance_user_kept',
    'has_photos',
    'has_transcript_corrections',
    'manual_speaker_assignments',
    'title_locked',
    'visibility',
    'smart_merge.role',
    'external_data.merge_metadata',
]


def tombstones_created_between(client: Any, uid: str, start: datetime, end: datetime) -> list[dict] | None:
    """The owner's deletion tombstones whose conversation ``created_at`` lies in ``[start, end]``."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('created_at', '>=', start))
        .where(filter=FieldFilter('created_at', '<=', end))
        .select(['created_at', 'deleted_at'])
        .limit(TOMBSTONE_PAGE)
    )
    rows = [doc.to_dict() or {} for doc in query.stream()]
    return None if len(rows) >= TOMBSTONE_PAGE else rows


def soft_deleted_created_between(client: Any, uid: str, start: datetime, end: datetime) -> list[dict] | None:
    """The owner's soft-deleted conversations created in ``[start, end]``; one page of the window, read by date."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('created_at', '>=', start))
        .where(filter=FieldFilter('created_at', '<=', end))
        .select(['deleted', 'created_at'])
        .limit(CREATED_PAGE)
    )
    rows = [doc.to_dict() or {} for doc in query.stream()]
    return None if len(rows) >= CREATED_PAGE else [row for row in rows if row.get('deleted')]


def rows_touching(client: Any, uid: str, start: datetime, end: datetime) -> list[dict] | None:
    """The owner's conversations whose span meets ``[start, end]``; the sync live-overlap query shape."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('finished_at', '>=', start))
        .where(filter=FieldFilter('started_at', '<=', end))
        .order_by('created_at', direction='DESCENDING')
        .select(ROW_FIELDS)
        .limit(ROW_PAGE)
    )
    rows = [dict(doc.to_dict() or {}, id=doc.id) for doc in query.stream()]
    return None if len(rows) >= ROW_PAGE else rows


def committed_from(client: Any, namespace: str, owner_key: str, start: float, end: float) -> list[dict]:
    """The owner's committed units captured in ``[start, end]`` (epoch seconds), oldest first, one page.

    Callers group the units around one unit into its chain; a full page only shortens it, so its total stays a
    lower bound.
    """
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('state', '==', 'committed'))
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .where(filter=FieldFilter('capture_at', '>=', start))
        .where(filter=FieldFilter('capture_at', '<=', end))
        .order_by('capture_at')
        .order_by('segment_id')
        .select(NEIGHBOUR_FIELDS)
        .limit(NEIGHBOUR_PAGE)
    )
    return [doc.to_dict() or {} for doc in query.stream()]
