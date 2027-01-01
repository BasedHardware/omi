"""Bounded metadata reads behind missing-target placement: nearby deletions, rows in the unit's time, neighbours.

No transcript or conversation title is read (user-edit markers including ``user_corrections`` are selected to guard
joins). Each read is one indexed query with a small limit.
A full page of deletions or rows answers ``None`` ("cannot rule out"), so the caller keeps the unit held.
"""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

from database.owner_edit_fields import OWNER_EDIT_FIELDS

TOMBSTONE_PAGE = 32
# Pages sized for an owner whose whole backlog is being placed: this run's own rows and absorbed rows count too.
ROW_PAGE = 256
CREATED_PAGE = 1024
UNIT_PAGE = 256
UNIT_FIELDS = [
    'segment_id',
    'capture_at',
    'duration_seconds',
    'capture_time_trust',
    'projection_binding.source',
    'projection_binding.client_device_id',
    'projection_binding.is_locked',
    'result.outcome',
]
ROW_FIELDS = [
    'created_at',
    'started_at',
    'finished_at',
    'deleted',
    'sync_merged_into',
    'source',
    'client_device_id',
    'is_locked',
    'recovery_run_id',
    # What a user's edit leaves (guard.user_edited): placement never joins such a row, so it is not this run's to grow.
    *OWNER_EDIT_FIELDS,
    'user_corrections_compressed',
    'title_locked',
    'v3_derived',
    'sync_live_target',
    'visibility',
    'smart_merge.role',
    'external_data.merge_metadata',
]


def tombstones_created_between(client: Any, uid: str, start: datetime, end: datetime) -> list[dict] | None:
    """The owner's deletion tombstones whose conversation ``created_at`` lies in ``[start, end]``.

    A tombstone stored with an empty ``created_at`` (its row had none) is a deletion at an unknown time, so it may lie
    next to any unit: one such tombstone is returned alone, and the caller keeps the unit held.
    """
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    unknown = tombstones.where(filter=FieldFilter('created_at', '==', None)).select(['created_at']).limit(1)
    unknown_rows = [doc.to_dict() or {} for doc in unknown.stream()]
    if unknown_rows:
        return [{'created_at': None}]
    query = (
        tombstones.where(filter=FieldFilter('created_at', '>=', start))
        .where(filter=FieldFilter('created_at', '<=', end))
        .select(['created_at', 'deleted_at'])
        .limit(TOMBSTONE_PAGE)
    )
    rows = [doc.to_dict() or {} for doc in query.stream()]
    return None if len(rows) >= TOMBSTONE_PAGE else rows


def rows_created_between(client: Any, uid: str, start: datetime, end: datetime) -> list[dict] | None:
    """The owner's conversations created in ``[start, end]``, the soft-deleted ones included."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('created_at', '>=', start))
        .where(filter=FieldFilter('created_at', '<=', end))
        .select(ROW_FIELDS)
        .limit(CREATED_PAGE)
    )
    rows = [dict(doc.to_dict() or {}, id=doc.id) for doc in query.stream()]
    return None if len(rows) >= CREATED_PAGE else rows


def row(client: Any, uid: str, conversation_id: str) -> dict | None:
    """One conversation's ``ROW_FIELDS``: the row an absorbed one went into, when the pages above missed it."""
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    found = ref.get(field_paths=ROW_FIELDS)
    return dict(found.to_dict() or {}, id=conversation_id) if found.exists else None


def rows_touching(
    client: Any, uid: str, start: datetime, end: datetime, *, transaction: Any = None
) -> list[dict] | None:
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
    documents = query.stream(transaction=transaction) if transaction is not None else query.stream()
    rows = [dict(doc.to_dict() or {}, id=doc.id) for doc in documents]
    return None if len(rows) >= ROW_PAGE else rows


def committed_between(client: Any, namespace: str, owner_key: str, start: float, end: float) -> list[dict] | None:
    """The owner's committed units captured in ``[start, end]`` (epoch seconds), oldest first."""
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('state', '==', 'committed'))
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .where(filter=FieldFilter('capture_at', '>=', start))
        .where(filter=FieldFilter('capture_at', '<=', end))
        .order_by('capture_at')
        .order_by('segment_id')
        .select(UNIT_FIELDS)
        .limit(UNIT_PAGE)
    )
    units = [doc.to_dict() or {} for doc in query.stream()]
    return None if len(units) >= UNIT_PAGE else units
