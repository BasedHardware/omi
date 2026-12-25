"""Whether a held source copy of an owner still waits for its words.

Apart from ``held_copy_deletions``, because ``conversations_v3`` asks it inside its own transaction and must not import
the upload ledger, which binds the Redis client.
"""

from typing import Any

from google.cloud import firestore

HOLDS = 'stt_cap_holds'


def awaits_words(client: Any, uid: str, tx: Any) -> bool:
    """Whether an upload that is not finished yet has one of the owner's copies behind it."""
    holds = client.collection('users').document(uid).collection(HOLDS)
    admitted = holds.where(filter=firestore.FieldFilter('state', '==', 'batch_admitted'))
    return bool(list(admitted.select([]).limit(1).stream(transaction=tx)))
