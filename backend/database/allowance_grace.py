"""The automatic grace grant: the account fields it is decided on and its one users-root write."""

from typing import Any

from google.cloud import firestore

from config.support_credit import FIELD
from database import go_paid_release
from database._client import get_data_plane_firestore_client
from database.account_deletion_marker import account_deletion_document


def read_account(uid: str, *, firestore_client: Any = None) -> dict | None:
    """The support credit on record for one account, or None when the account is gone."""
    client = firestore_client or get_data_plane_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=[FIELD])
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def write_grant(uid: str, grant_id: str, entry: dict[str, int], *, firestore_client: Any = None) -> bool:
    """Store the grant unless the account is being deleted or already has a credit on record.

    An update, never a merge: an erased users root is not restored.
    """
    client = firestore_client or get_data_plane_firestore_client()
    if account_deletion_document(uid, firestore_client=client).get().exists:
        return False
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def write(transaction) -> bool:
        snapshot = ref.get([FIELD], transaction=transaction)
        if not snapshot.exists or (snapshot.to_dict() or {}).get(FIELD):
            return False
        transaction.update(ref, {FIELD: {grant_id: entry}})
        go_paid_release.owe(transaction, client, uid)
        return True

    return write(client.transaction(max_attempts=1))
