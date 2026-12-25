"""One declined first trial charge per account, retained after expiry, and the read of Free funding facts."""

from google.cloud.firestore_v1 import transactional

from config.support_credit import FIELD as CREDIT
from database import _client, go_paid_release
from models.pre_pairing_quarantine import utc_datetime

FIELD = 'cloud_admission_grace'
# Written once by database.device_pairing_state; only ever read here.
FIRST_PAIRED = 'first_device_paired_at'


def first_paired_seconds(user_data) -> int | None:
    """Unix second of the account's first pendant pairing; absent or malformed is None."""
    paired_at = utc_datetime((user_data or {}).get(FIRST_PAIRED))
    return None if paired_at is None else int(paired_at.timestamp())


def read_funding(uid, *, include_credit, firestore_client=None):
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    fields = [FIELD, FIRST_PAIRED, CREDIT] if include_credit else [FIELD, FIRST_PAIRED]
    snapshot = client.collection('users').document(uid).get(field_paths=fields)
    if not snapshot.exists:
        raise LookupError('Missing user during admission')
    data = snapshot.to_dict()
    return data.get(FIELD), data.get(CREDIT), first_paired_seconds(data)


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
