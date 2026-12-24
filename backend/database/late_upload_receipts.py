"""Rule out, without its bytes, every receipt that could change the answer to one late upload."""

from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter, Or

from database.sync_content_documents import sync_content_document

_ROW_LIMIT = 4


def has_deciding_receipt(client: Any, uid: str, record_content_id: str, *, transaction: Any) -> bool:
    """Whether some row could change a Go-custody owner's answer for a late upload to this recording.

    The rows that matter, whichever bytes were sent: a file the owner cancelled, a Go receipt bound to this
    recording, or Go's own fence on it. Python's aliases for the recording match the query but change nothing.
    Bills one read when nothing matches. A full page may hide a row, so it counts as deciding.
    """
    ledger = sync_content_document(client, uid, record_content_id).parent
    query = ledger.where(
        filter=Or(
            [
                FieldFilter('status', '==', 'owner_cancelled'),
                FieldFilter('record_content_id', '==', record_content_id),
                FieldFilter('__name__', '==', ledger.document(record_content_id)),
            ]
        )
    )
    rows = [
        row.to_dict() for row in query.select(('status', 'engine')).limit(_ROW_LIMIT).stream(transaction=transaction)
    ]
    return len(rows) == _ROW_LIMIT or any(
        row.get('status') == 'owner_cancelled' or row.get('engine') == 'go' for row in rows
    )
