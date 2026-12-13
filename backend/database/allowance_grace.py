"""The automatic grace grant: the account fields it is decided on and its one users-root write."""

from collections.abc import Mapping
from typing import Any

from google.cloud import firestore

from config.support_credit import FIELD
from database._client import get_data_plane_firestore_client
from database.account_deletion_marker import account_deletion_document


def read_account(uid: str, *, firestore_client: Any = None) -> dict | None:
    """The support credit on record for one account, or None when the account is gone."""
    client = firestore_client or get_data_plane_firestore_client()
    snapshot = client.collection('users').document(uid).get(field_paths=[FIELD])
    return (snapshot.to_dict() or {}) if snapshot.exists else None


def open_to_grant(record: Any, grant_id: str, ended_by: int) -> bool:
    """No credit on record, or only an earlier grace that ended at or before ``ended_by``."""
    if not record:
        return True
    if not isinstance(record, Mapping) or set(record) != {grant_id} or not isinstance(record[grant_id], Mapping):
        return False
    expires_at = record[grant_id].get('expires_at')
    return type(expires_at) is int and expires_at <= ended_by


def write_grant(uid: str, grant_id: str, entry: dict[str, int], *, ended_by: int, firestore_client: Any = None) -> bool:
    """Store the grant unless the account is being deleted or is not open to one (``open_to_grant``).

    An update, never a merge: an erased users root is not restored.
    """
    client = firestore_client or get_data_plane_firestore_client()
    if account_deletion_document(uid, firestore_client=client).get().exists:
        return False
    ref = client.collection('users').document(uid)

    @firestore.transactional
    def write(transaction) -> bool:
        snapshot = ref.get([FIELD], transaction=transaction)
        if not snapshot.exists or not open_to_grant((snapshot.to_dict() or {}).get(FIELD), grant_id, ended_by):
            return False
        transaction.update(ref, {FIELD: {grant_id: entry}})
        return True

    return write(client.transaction(max_attempts=1))
