"""What a person deleted around a time, and the operator's word that its late sound may be shown.

Metadata only: no transcript or title is read.
"""

from datetime import datetime, timezone
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

MARK_PAGE = 500
MARK_FIELDS = ['created_at', 'started_at', 'finished_at', 'client_session_id', 'late_sound_shown_at']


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


def show_late_sound(client: Any, uid: str, mark_ids: list[str]) -> None:
    """Say on these marks that sound of their time may be shown. The rule skips them from now on."""
    marks = client.collection('users').document(uid).collection('deleted_conversations')
    for mark_id in mark_ids:
        marks.document(mark_id).update({'late_sound_shown_at': datetime.now(timezone.utc)})
