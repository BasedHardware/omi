"""What a person deleted around a time, and the operator's word that its late sound may be shown.

Metadata only: no transcript or title is read.
"""

from datetime import datetime, timezone
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

MARK_PAGE = 500
ROW_PAGE = 256
MARK_FIELDS = [
    'created_at',
    'started_at',
    'finished_at',
    'deleted_at',
    'client_device_id',
    'client_session_id',
    'has_merged_sources',
    'legal_hold_deferred',
    'late_sound_shown_at',
]
ROW_FIELDS = [
    'started_at',
    'finished_at',
    'client_device_id',
    'source',
    'capture_time_trust',
    'deleted',
    'discarded',
    'sync_merged_into',
    'recording',
    'deleted_spans',
    'claims',
    'v3_recording_ids',
    'v3_owner_deleted',
]


def marks_created_between(client: Any, uid: str, start: datetime, end: datetime) -> list[dict]:
    """The owner's newest deletion marks, by the time what they name was created."""
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('created_at', '>=', start))
        .where(filter=FieldFilter('created_at', '<=', end))
        .order_by('created_at', direction='DESCENDING')
        .select(MARK_FIELDS)
        .limit(MARK_PAGE)
    )
    return [dict(doc.to_dict() or {}, id=doc.id) for doc in query.stream()]


def marks_named(client: Any, uid: str, mark_ids: list[str]) -> dict[str, dict]:
    """Those of these deletion marks that are there."""
    marks = client.collection('users').document(uid).collection('deleted_conversations')
    found = (marks.document(mark_id).get(field_paths=MARK_FIELDS) for mark_id in mark_ids)
    return {mark.id: dict(mark.to_dict() or {}, id=mark.id) for mark in found if mark.exists}


def rows_between(client: Any, uid: str, start: datetime, end: datetime) -> list[dict]:
    """The owner's conversations and recordings whose span meets ``[start, end]``."""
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
    return [dict(doc.to_dict() or {}, id=doc.id) for doc in query.stream()]


def show_late_sound(client: Any, uid: str, mark_ids: list[str], recording_ids: list[str]) -> None:
    """Say on these marks that sound of their time may be shown. The rule skips them from now on.

    Then say it on the recordings: one that a builder pass read before stays pending, and the next pass shows it.
    """
    user = client.collection('users').document(uid)
    for mark_id in mark_ids:
        user.collection('deleted_conversations').document(mark_id).update(
            {'late_sound_shown_at': datetime.now(timezone.utc)}
        )
    for recording_id in recording_ids:
        user.collection('conversations').document(recording_id).update(
            {'late_sound_shown_at': datetime.now(timezone.utc)}
        )
