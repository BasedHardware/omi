"""The owner's deletions that a late recording must not bring back (utils/batch_pipeline/late_rollover.py)."""

from datetime import datetime
from typing import Any

from google.cloud.firestore_v1 import FieldFilter

DELETION_PAGE = 64


def deletions_since(
    client: Any, uid: str, since: datetime, *, transaction: Any = None, timeout: float = 2.0
) -> list[dict] | None:
    """Markers of the conversations deleted at or after ``since``. None: more than one page, so nothing is ruled out.

    Audio is deleted after it is recorded, so ``since`` is the start of the audio. ``created_at`` cannot select them:
    a conversation made from a late upload can carry another time than its audio.
    """
    query = (
        client.collection('users')
        .document(uid)
        .collection('deleted_conversations')
        .where(filter=FieldFilter('deleted_at', '>=', since))
        .select(['created_at', 'started_at', 'has_merged_sources'])
        .limit(DELETION_PAGE)
    )
    docs = query.stream() if transaction is None else query.stream(transaction=transaction, timeout=timeout, retry=None)
    rows = [{**(doc.to_dict() or {}), 'id': doc.id} for doc in docs]
    return None if len(rows) >= DELETION_PAGE else rows
