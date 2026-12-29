"""One declined first trial charge per account, retained after expiry, and the read of Free funding facts."""

from datetime import datetime, timezone
from math import ceil

from google.cloud.firestore_v1 import transactional
from google.cloud.firestore_v1.base_query import FieldFilter

from config.support_credit import FIELD as CREDIT
from database import _client, go_paid_release
from models.pre_pairing_quarantine import is_pre_pairing_quarantined, utc_datetime

FIELD = 'cloud_admission_grace'
# Written once by database.device_pairing_state; only ever read here.
FIRST_PAIRED = 'first_device_paired_at'
PENDANT_USE_BY = 'pendant_use_by_v1'


def first_paired_seconds(user_data) -> int | None:
    """Unix second of the account's first pendant pairing; absent or malformed is None."""
    paired_at = utc_datetime((user_data or {}).get(FIRST_PAIRED))
    return None if paired_at is None else int(paired_at.timestamp())


def pendant_use_by(uid: str, cutoff: float, *, firestore_client=None) -> datetime | None:
    """A witness at or before cutoff, using the existing descending conversations_source_created index."""
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    rows = (
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('source', 'in', ['omi', 'friend']))
        .where(filter=FieldFilter('created_at', '<=', datetime.fromtimestamp(cutoff, timezone.utc)))
        .order_by('created_at', direction='DESCENDING')
        .limit(5)
        .select(['created_at', 'pre_pairing_quarantined', 'home_hidden_reason'])
        .get()
    )
    for snapshot in rows:
        row = snapshot.to_dict() or {}
        created = row.get('created_at')
        if (
            is_pre_pairing_quarantined(row)
            or not isinstance(row.get('pre_pairing_quarantined', False), bool)
            or not isinstance(row.get('home_hidden_reason', ''), (str, type(None)))
            or not isinstance(created, datetime)
            or created.tzinfo is None
            or not 0 < created.timestamp() <= cutoff
        ):
            continue
        return created
    return None


def read_funding(uid, *, include_credit, firestore_client=None, window=None):
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    fields = [FIELD, FIRST_PAIRED, CREDIT] if include_credit else [FIELD, FIRST_PAIRED]
    if window is None:
        fields.append(PENDANT_USE_BY)
    snapshot = client.collection('users').document(uid).get(field_paths=fields)
    if not snapshot.exists:
        raise LookupError('Missing user during admission')
    data = snapshot.to_dict()
    paired = first_paired_seconds(data)
    if window is None:
        # Percentage uploads need only an upper bound. Round up so fractional seconds
        # cannot shorten the window. Never expose this bound as the app's pairing date.
        witness = data.get(PENDANT_USE_BY)
        if isinstance(witness, datetime) and witness.tzinfo is not None and witness.timestamp() > 0:
            bound = ceil(witness.timestamp())
            paired = bound if paired is None else min(paired, bound)
    else:
        cutoff, now = window
        if paired is not None and paired > now:
            paired = None
        # Only membership matters. Check for expired use first so neither a late stamp nor
        # repeated recent activity can restart the window. Never persist a witness as first use.
        if paired is None or paired > cutoff:
            expired = pendant_use_by(uid, cutoff, firestore_client=client)
            if expired is not None:
                paired = int(expired.timestamp())
            elif paired is None:
                recent = pendant_use_by(uid, now, firestore_client=client)
                if recent is not None:
                    paired = int(recent.timestamp())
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
