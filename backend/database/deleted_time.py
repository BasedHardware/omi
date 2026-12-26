"""``users/{uid}/deletion_times/current``: the time this account's owner deleted.

It belongs to the account, never to a recorder: the next owner of a necklace does not inherit it, and it goes
with the account. Only a deletion of a period or of everything sets it. Deleting single conversations never does.
"""

from datetime import datetime, timezone
from typing import Any

from config.deleted_time import COLLECTION, DOCUMENT, DeletedSpan, DeletedTimeUnreadable, Mode, mode, parse_spans
from database._client import get_firestore_client

READ_SECONDS = 3
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def reference(client: Any, uid: str) -> Any:
    return client.collection('users').document(uid).collection(COLLECTION).document(DOCUMENT)


def read_spans(uid: str, *, firestore_client: Any = None, transaction: Any = None) -> tuple[DeletedSpan, ...]:
    """The deleted spans. Raises when they cannot be read: a failed read is not "nothing was deleted"."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    snapshot = reference(client, uid).get(transaction=transaction, retry=None, timeout=READ_SECONDS)
    return parse_spans(snapshot.to_dict() if snapshot.exists else None)


def deleted_intervals(uid: str, *, firestore_client: Any = None, transaction: Any = None) -> list[dict[str, datetime]]:
    """What a reader of recordings must leave out, in the shape of ``deleted_spans``. Reads nothing unless on."""
    if mode() is not Mode.ON:
        return []
    return [
        {
            'start': _EPOCH if span.start is None else datetime.fromtimestamp(span.start, timezone.utc),
            'end': datetime.fromtimestamp(span.end, timezone.utc),
        }
        for span in read_spans(uid, firestore_client=firestore_client, transaction=transaction)
    ]


__all__ = ['DeletedTimeUnreadable', 'deleted_intervals', 'read_spans', 'reference']
