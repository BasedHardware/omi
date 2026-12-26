"""Accounts whose hidden speech no timer erases: ``timed_erasure_keeps/{uid}``.

Operators keep this list outside the code, for people with an open case, and send all of it with
``scripts/support/ops.py timed-erasure-keeps send``. The end of a term asks it right before it erases
(``conversations_v3_hidden_speech.py``; Go: ``docstore/timed_erasure.go``). Without a list, or with one that nobody has
sent for ``FRESH_FOR``, nobody's speech is erased. It stops no deletion that a person asked for. Server-only: no API
returns it, and the account wipe erases the account's row (``config/storage_retention_registry.yaml``).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from database.account_deletion_marker import account_deletion_firestore_client
from database.firestore_retry import FIRESTORE_NO_RETRY

COLLECTION = 'timed_erasure_keeps'
# Not an account: the row that says when the whole list was sent last.
SENT = '_sent'
FRESH_FOR = timedelta(days=3)
READ_TIMEOUT_SECONDS = 3.0
LIST_TIMEOUT_SECONDS = 10.0


def why_kept(
    uid: str, now: datetime, *, firestore_client: Any | None = None, transaction: Any | None = None
) -> str | None:
    """Why no timer may erase this account's speech now: ``listed``, ``no_list``, or None when it may."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    row = client.collection(COLLECTION).document(uid)
    if row.get(transaction=transaction, timeout=READ_TIMEOUT_SECONDS).exists:
        return 'listed'
    sent = sent_at(client, transaction)
    return None if sent is not None and now - sent < FRESH_FOR else 'no_list'


def sent_at(client: Any, transaction: Any | None = None) -> datetime | None:
    """When all of the list was sent last. None also when the stored time cannot be read: the next send replaces it."""
    row = client.collection(COLLECTION).document(SENT).get(transaction=transaction, timeout=READ_TIMEOUT_SECONDS)
    sent = (row.to_dict() or {}).get('sent_at')
    return sent if isinstance(sent, datetime) and sent.tzinfo is not None else None


def listed(client: Any) -> frozenset[str]:
    rows = client.collection(COLLECTION).select([]).stream(retry=FIRESTORE_NO_RETRY, timeout=LIST_TIMEOUT_SECONDS)
    return frozenset(row.id for row in rows if row.id != SENT)


def send(uids: frozenset[str], before: frozenset[str], *, now: datetime, client: Any) -> None:
    """Make the stored list (``before``) this one. It counts as sent only when all of it is written."""
    rows = client.collection(COLLECTION)
    for uid in uids - before:
        rows.document(uid).set({'listed_at': now}, retry=FIRESTORE_NO_RETRY, timeout=LIST_TIMEOUT_SECONDS)
    for uid in before - uids:
        rows.document(uid).delete(retry=FIRESTORE_NO_RETRY, timeout=LIST_TIMEOUT_SECONDS)
    rows.document(SENT).set(
        {'sent_at': now, 'accounts': len(uids)}, retry=FIRESTORE_NO_RETRY, timeout=LIST_TIMEOUT_SECONDS
    )
