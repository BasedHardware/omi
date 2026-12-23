"""One declined first trial charge per account, retained after expiry."""

from google.cloud.firestore_v1 import transactional

from config.support_credit import FIELD as CREDIT
from database import _client, go_paid_release

FIELD = 'cloud_admission_grace'


def read_funding(uid, *, include_credit, firestore_client=None):
    client = firestore_client if firestore_client is not None else _client.get_firestore_client()
    fields = [FIELD, CREDIT] if include_credit else [FIELD]
    snapshot = client.collection('users').document(uid).get(field_paths=fields)
    if not snapshot.exists:
        raise LookupError('Missing user during admission')
    data = snapshot.to_dict()
    return data.get(FIELD), data.get(CREDIT)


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
