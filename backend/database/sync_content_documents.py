"""Canonical owner-scoped sync receipt address and retention shared by intake writers."""

from typing import Any

from google.cloud.firestore_v1.base_query import And, FieldFilter, Or

from utils.sync.stage import collection_name

LEDGER_RETENTION_DAYS = 45


def sync_content_document(client: Any, uid: str, content_id: str) -> Any:
    collection = collection_name('sync_content_ledger')
    return client.collection('users').document(uid).collection(collection).document(content_id)


def has_deciding_receipt(client: Any, uid: str, record_content_id: str, *, transaction: Any) -> bool:
    """Whether some row could change a Go-custody owner's answer for a late upload to this recording.

    One billed read, whichever bytes were sent: a file the owner cancelled, a Go receipt bound to this recording,
    or Go's own fence on it. Every disjunct is equality-only, served by automatic single-field indexes.
    """
    ledger = sync_content_document(client, uid, record_content_id).parent
    by_go = FieldFilter('engine', '==', 'go')
    query = ledger.where(
        filter=Or(
            [
                FieldFilter('status', '==', 'owner_cancelled'),
                And([FieldFilter('record_content_id', '==', record_content_id), by_go]),
                And([FieldFilter('__name__', '==', ledger.document(record_content_id)), by_go]),
            ]
        )
    )
    return any(True for _ in query.select(()).limit(1).stream(transaction=transaction))
