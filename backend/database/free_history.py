"""What the flag ``free-history-30d`` stores and asks about an account. See ``backend/docs/free-history-30d.md``."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter, transactional

from ._client import db

# When the account was first told, and from when its older notes may be hidden: the date it was shown.
NOTICE_FIELD = 'free_history_notice_at'
STARTS_FIELD = 'free_history_starts_at'
# Any of these on a row means its owner does not see it as a note today.
_UNSEEN_FIELDS = (
    'recording',
    'is_locked',
    'discarded',
    'deleted',
    'sync_merged_into',
    'home_hidden_reason',
    'pre_pairing_quarantined',
)


def get_app_versions(uid: str, *, firestore_client: Any | None = None) -> list[tuple[Any, Any]]:
    """Platform and newest app version of every device of this account, as ``record_client_device`` stored them."""
    devices = (firestore_client or db).collection('users').document(uid).collection('client_devices')
    rows = [doc.to_dict() or {} for doc in devices.select(['platform', 'app_version']).limit(200).stream()]
    return [(row.get('platform'), row.get('app_version')) for row in rows]


def has_note_before(uid: str, before: datetime, *, firestore_client: Any | None = None) -> bool:
    """Whether one of the 50 newest rows created before ``before`` is a note its owner sees today."""
    notes = (firestore_client or db).collection('users').document(uid).collection('conversations')
    older = (
        notes.where(filter=FieldFilter('created_at', '<', before))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .select(['status', *_UNSEEN_FIELDS])
        .limit(50)
    )
    for doc in older.stream():
        row = doc.to_dict() or {}
        if row.get('status') != 'in_progress' and not any(row.get(name) for name in _UNSEEN_FIELDS):
            return True
    return False


def record_notice(
    uid: str, at: datetime, starts_at: datetime, *, channel: str, firestore_client: Any | None = None
) -> bool:
    """Store when this account was first told, and the date it was shown. A later call changes nothing."""
    client = firestore_client or db
    ref = client.collection('users').document(uid)

    @transactional
    def store(transaction: Any) -> bool:
        snapshot = ref.get([NOTICE_FIELD], transaction=transaction)
        if not snapshot.exists or (snapshot.to_dict() or {}).get(NOTICE_FIELD):
            return False
        transaction.update(ref, {NOTICE_FIELD: at, STARTS_FIELD: starts_at, 'free_history_notice_channel': channel})
        return True

    return store(client.transaction())
