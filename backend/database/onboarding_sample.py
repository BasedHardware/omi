"""Once-per-account claim for the onboarding sample conversation.

``users/{uid}.onboarding_sample_conversation`` holds ``{conversation_id, claimed_at}`` once the sample was
written. It outlives the conversation, so an owner who deleted the sample never gets it back.
"""

from datetime import datetime, timezone
from typing import Any, Optional

from google.cloud import firestore

from database._client import get_firestore_client

FIELD = 'onboarding_sample_conversation'


@firestore.transactional
def _claim(transaction: Any, ref: Any, conversation_id: str, now: datetime) -> Optional[bool]:
    snapshot = ref.get(transaction=transaction)
    if not snapshot.exists:
        return None
    if (snapshot.to_dict() or {}).get(FIELD):
        return False
    transaction.update(ref, {FIELD: {'conversation_id': conversation_id, 'claimed_at': now}})
    return True


def claim(uid: str, conversation_id: str, *, firestore_client: Any = None) -> Optional[bool]:
    """True: this call owns the one sample write. False: already claimed. None: no user document."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid)
    return _claim(client.transaction(), ref, conversation_id, datetime.now(timezone.utc))


def release(uid: str, *, firestore_client: Any = None) -> None:
    """Undo a claim whose conversation write failed, so the next call can try again."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    client.collection('users').document(uid).update({FIELD: firestore.DELETE_FIELD})
