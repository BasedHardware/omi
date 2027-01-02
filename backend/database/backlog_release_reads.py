"""Bounded reads of one account's recordings for the held speech release: times, source and device, never words.

One attempt each. A slow or failed read reaches the caller, which then releases nothing.
"""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

READ_TIMEOUT_SECONDS = 2.0
RECORDING_FIELDS = [
    'started_at',
    'finished_at',
    'source',
    'client_device_id',
    'capture_time_trust',
    'v3_derived',
    'deleted',
    'server_batch_audio_end',
    'audio_files',
]
MARKER_FIELDS = ['deleted_at', 'created_at', 'started_at', 'has_merged_sources']


def recordings_started_between(client: Any, uid: str, start: datetime, end: datetime, limit: int) -> list[dict]:
    """At most ``limit`` rows of every layer, hidden ones included. A full page may miss some.

    A deleted one is here only until its row is erased; after that ``deletion_markers`` is what is left of it.
    """
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('started_at', '>=', start))
        .where(filter=FieldFilter('started_at', '<=', end))
        .order_by('started_at')
        .select(RECORDING_FIELDS)
        .limit(limit)
    )
    return [dict(row.to_dict() or {}, id=row.id) for row in query.stream(timeout=READ_TIMEOUT_SECONDS, retry=None)]


def first_recordings(client: Any, uid: str, limit: int) -> list[dict]:
    query = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .order_by('started_at')
        .select(RECORDING_FIELDS)
        .limit(limit)
    )
    return [dict(row.to_dict() or {}, id=row.id) for row in query.stream(timeout=READ_TIMEOUT_SECONDS, retry=None)]


def deletion_markers(client: Any, uid: str, limit: int) -> list[dict]:
    """What is left of this account's deleted conversations: times only. A full page may miss some.

    Not filtered by start: markers written before December 23, 2026 have none, and a filter would drop them silently.
    """
    query = (
        client.collection('users').document(uid).collection('deleted_conversations').select(MARKER_FIELDS).limit(limit)
    )
    return [row.to_dict() or {} for row in query.stream(timeout=READ_TIMEOUT_SECONDS, retry=None)]
