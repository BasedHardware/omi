"""Rule out, without its bytes, every receipt that could change the answer to one late upload."""

from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter, Or

from config.sync_owner_cancel import OWNER_CANCEL_REQUESTED_FIELD, owner_cancelled
from database.sync_content_documents import sync_content_document

_ROW_LIMIT = 4


def has_deciding_receipt(client: Any, uid: str, record_content_id: str, *, transaction: Any) -> bool:
    """Whether some row could change a Go-custody owner's answer for a late upload to this recording.

    The rows that matter, whichever bytes were sent: a file the owner cancelled, a Go receipt bound to this
    recording, or Go's own fence on it. Python's aliases for the recording match the query but change nothing.
    A file whose deletion keeps text in a conversation has another status: it is seen when bound to this recording.
    Bills two reads when nothing matches. A full page may hide a row, so it counts as deciding.
    """
    fence = sync_content_document(client, uid, record_content_id)
    fence_row = fence.get(transaction=transaction).to_dict() or {}
    if fence_row.get('engine') == 'go':
        return True
    # The fence is its own read: Firestore refuses a document-name branch in this OR without a new index.
    query = fence.parent.where(
        filter=Or(
            [
                FieldFilter('status', '==', 'owner_cancelled'),
                FieldFilter('record_content_id', '==', record_content_id),
            ]
        )
    )
    rows = [
        row.to_dict()
        for row in query.select(('status', 'engine', OWNER_CANCEL_REQUESTED_FIELD))
        .limit(_ROW_LIMIT)
        .stream(transaction=transaction)
    ]
    return len(rows) == _ROW_LIMIT or any(owner_cancelled(row) or row.get('engine') == 'go' for row in rows)
