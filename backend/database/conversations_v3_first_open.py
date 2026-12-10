"""The first explicit open of a v3 conversation, stamped once on its document."""

from datetime import datetime

from google.cloud import firestore

from database._client import get_firestore_client

FIELD = 'v3_first_opened_at'


def stamp(uid: str, conversation_id: str, at: datetime, *, firestore_client=None) -> bool:
    """Write ``FIELD`` unless the conversation already has it or is gone. True when this call wrote it.

    The detail read and the summary stream of one open both arrive here with a row loaded before either wrote,
    so the claim reads the one field inside the transaction: exactly one of them wins.
    """
    client = firestore_client or get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)

    @firestore.transactional
    def claim(tx):
        snapshot = ref.get(field_paths=[FIELD], transaction=tx)
        if not snapshot.exists or (snapshot.to_dict() or {}).get(FIELD) is not None:
            return False
        tx.update(ref, {FIELD: at})
        return True

    return claim(client.transaction())
