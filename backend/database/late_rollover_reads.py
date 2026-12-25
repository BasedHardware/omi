"""What of a person a late recording must respect (utils/batch_pipeline/late_rollover.py): deletions, and older units."""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

DELETION_PAGE = 64
UNIT_PAGE = 256
UPLOAD_PAGE = 2000
UNIT_FIELDS = [
    'state',
    'recovery_state',
    'capture_at',
    'duration_seconds',
    'projection_binding.source',
    'projection_binding.client_device_id',
    'projection_binding.own_run',
]


def deletions_since(client: Any, uid: str, since: datetime, limit: int = DELETION_PAGE) -> list[dict] | None:
    """Markers of the conversations deleted at or after ``since``. None: ``limit`` or more, so nothing is ruled out.

    Audio is deleted after it is recorded, so ``since`` is the start of the audio. ``created_at`` cannot select them:
    a conversation made from a late upload can carry another time than its audio.
    """
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('deleted_at', '>=', since))
        .select(['created_at', 'started_at', 'has_merged_sources'])
        .limit(limit)
    )
    rows = [{**(doc.to_dict() or {}), 'id': doc.id} for doc in query.stream()]
    return None if len(rows) >= limit else rows


def units_between(client: Any, namespace: str, owner_key: str, start: float, end: float) -> list[dict] | None:
    """The owner's units captured in ``[start, end]`` (epoch seconds) that still exist, whatever became of them.

    Finished ones expire after 45 days, unfinished ones do not. None: a full page, so more may be waiting.
    """
    query = (
        client.collection(f'{namespace}_jobs')
        .where(filter=FieldFilter('owner_key', '==', owner_key))
        .where(filter=FieldFilter('merge_pending', 'in', [True, False]))
        .where(filter=FieldFilter('capture_at', '>=', start))
        .where(filter=FieldFilter('capture_at', '<=', end))
        .order_by('capture_at')
        .order_by('segment_id')
        .select(UNIT_FIELDS)
        .limit(UNIT_PAGE)
    )
    units = [doc.to_dict() or {} for doc in query.stream()]
    return None if len(units) >= UNIT_PAGE else units


def python_uploads(client: Any, namespace: str) -> list[dict]:
    """Every upload Python took for late_rollover_python, finished or not, until its intake row expires."""
    query = (
        client.collection(f'{namespace}_intakes')
        .where(filter=FieldFilter('late_rollover', '==', True))
        .select(['owner_id', 'content_id', 'segment_ids'])
        .limit(UPLOAD_PAGE)
    )
    uploads = [doc.to_dict() or {} for doc in query.stream()]
    if len(uploads) >= UPLOAD_PAGE:
        raise ValueError('too many uploads to say that none is waiting')
    return uploads
