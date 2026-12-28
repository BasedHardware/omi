"""One declined first trial charge per account, retained after expiry, and the read of Free funding facts."""

from datetime import datetime, timezone

from google.cloud.firestore_v1 import transactional
from google.cloud.firestore_v1.base_query import FieldFilter

from config.support_credit import FIELD as CREDIT
from database import _client, go_paid_release
from models.pre_pairing_quarantine import is_pre_pairing_quarantined, utc_datetime

FIELD = 'cloud_admission_grace'
# Written once by database.device_pairing_state; only ever read here.
FIRST_PAIRED = 'first_device_paired_at'


def first_paired_seconds(user_data) -> int | None:
    """Unix second of the account's first pendant pairing; absent or malformed is None."""
    paired_at = utc_datetime((user_data or {}).get(FIRST_PAIRED))
    return None if paired_at is None else int(paired_at.timestamp())


def pendant_use_by(uid: str, cutoff: float, *, firestore_client=None) -> int | None:
    """A witness at or before cutoff, using the existing descending conversations_source_created index."""
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    rows = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('source', 'in', ['omi', 'friend']))
        .where(filter=FieldFilter('created_at', '<=', datetime.fromtimestamp(cutoff, timezone.utc)))
        .order_by('created_at', direction='DESCENDING')
        .limit(1)
        .select(['created_at', 'pre_pairing_quarantined', 'home_hidden_reason'])
        .get()
    )
    if not rows:
        return None
    row = rows[0].to_dict()
    if is_pre_pairing_quarantined(row) or not isinstance(row.get('created_at'), datetime):
        raise LookupError('Uncertain pendant history')
    return int(row['created_at'].timestamp())


def read_funding(uid, *, include_credit, firestore_client=None, window=None):
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    fields = [FIELD, FIRST_PAIRED, CREDIT] if include_credit else [FIELD, FIRST_PAIRED]
    snapshot = client.collection('users').document(uid).get(field_paths=fields)
    if not snapshot.exists:
        raise LookupError('Missing user during admission')
    data = snapshot.to_dict()
    paired = first_paired_seconds(data)
    if window is not None:
        cutoff, now = window
        if paired is not None and paired > now:
            paired = None
        # Only membership matters. Check for expired use first so neither a late stamp nor
        # repeated recent activity can restart the window. Never persist a witness as first use.
        if paired is None or paired > cutoff:
            expired = pendant_use_by(uid, cutoff, firestore_client=client)
            if expired is not None:
                paired = expired
            elif paired is None:
                paired = pendant_use_by(uid, now, firestore_client=client)
    return data.get(FIELD), data.get(CREDIT), paired


def stamp(uid: str, invoice_id: str, started_at: int, *, firestore_client=None) -> None:
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    ref = client.collection('users').document(uid)

    @transactional
    def write_once(tx):
        snapshot = ref.get(transaction=tx)
        if snapshot.exists and FIELD not in snapshot.to_dict():
            tx.update(
                ref,
                {
                    FIELD: {
                        'invoice_id': invoice_id,
                        'started_at': started_at,
                        'expires_at': started_at + 2 * 86400,
                        'consumed_at': None,
                    }
                },
            )
            go_paid_release.owe(tx, client, uid)

    _client.run_transactional(client, write_once)
