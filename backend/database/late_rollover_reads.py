"""The owner's deletions that a late recording must not bring back (utils/batch_pipeline/late_rollover.py)."""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

from database._client import get_data_plane_firestore_client

DELETION_PAGE = 64


def stopped() -> bool:
    """Whether late uploads are stopped until a person clears it, with ``disabled: false``.

    workerd writes the stop when it starts with a setting under which it marks conversations as deleted and leaves their
    audio (backend-go/cmd/workerd/finalization_runtime.go stopLateUploads). No code clears it.
    """
    stop = get_data_plane_firestore_client().collection('ops_kill_switches').document('late_rollover_upload')
    row = stop.get(retry=None, timeout=3)
    return row.exists and (row.to_dict() or {}).get('disabled') is not False


def deletions_since(client: Any, uid: str, since: datetime) -> list[dict] | None:
    """Markers of the conversations deleted at or after ``since``. None: more than one page, so nothing is ruled out.

    Audio is deleted after it is recorded, so ``since`` is the start of the audio, less what the phone's clock may have
    been off. ``created_at`` cannot select them: a conversation made from a late upload can carry another time than its
    audio.
    """
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('deleted_at', '>=', since))
        .select(['created_at', 'started_at', 'has_merged_sources'])
        .limit(DELETION_PAGE)
    )
    rows = [{**(doc.to_dict() or {}), 'id': doc.id} for doc in query.stream()]
    return None if len(rows) >= DELETION_PAGE else rows
