"""Reserve, publish and erase raw-live custody routes with the existing owner fences."""

import hashlib

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from database._client import get_firestore_client
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.legal_holds import external_write_fence
from database.raw_live_routes import route_ref, route_collection


def reserve(uid, cid, path, choose_bucket):
    client = get_firestore_client()
    ref = route_ref(client, uid, path)
    tombstone = client.collection('users').document(uid).collection(TOMBSTONES).document(cid)

    @firestore.transactional
    def commit(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            if tombstone.get(transaction=tx).exists:
                raise ValueError('raw-live reservation refused by conversation deletion')
            prior = ref.get(transaction=tx).to_dict()
            if prior is not None:
                if prior['path'] != path:
                    raise ValueError('raw-live reservation protection changed')
                return prior
            row = {'conversation_id': cid, 'bucket': choose_bucket(), 'path': path}
            tx.create(ref, row)
            return row

    return commit(client.transaction())


def _check_pending_erases(client, tx, uid, receipt):
    # Match pushd.CustodyEraseKey. StageErase reads this route in the same
    # transaction that creates the corresponding generation-specific row.
    pending = client.collection('custody_erase_owners').document(uid).collection('pending_custody_erases')
    for prefix in ('', 'manifest_'):
        target = (receipt['bucket'], receipt[prefix + 'path'], str(receipt[prefix + 'generation']))
        key = hashlib.sha256('\x00'.join(target).encode()).hexdigest()
        if pending.document(key).get(transaction=tx).exists:
            raise ValueError('raw-live custody generation pending erasure')


def publish(uid, cid, receipt):
    client = get_firestore_client()
    ref = route_ref(client, uid, receipt['path'])
    tombstone = client.collection('users').document(uid).collection(TOMBSTONES).document(cid)

    @firestore.transactional
    def commit(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx).to_dict()
            if (
                tombstone.get(transaction=tx).exists
                or not row
                or row['bucket'] != receipt['bucket']
                or row['path'] != receipt['path']
            ):
                raise ValueError('raw-live custody reservation is unavailable')
            prior = row.get('receipt')
            if prior is not None:
                if prior != receipt:
                    raise ValueError('raw-live custody receipt changed')
                return
            _check_pending_erases(client, tx, uid, receipt)
            tx.update(ref, {'published_for': cid, 'receipt': receipt})

    commit(client.transaction())


def delete_conversation_routes(uid, cid):
    client = get_firestore_client()
    routes = route_collection(client, uid).where(filter=FieldFilter('conversation_id', '==', cid))
    while batch := list(routes.limit(200).stream(timeout=30, retry=None)):
        commit = client.batch()
        for snapshot in batch:
            commit.delete(snapshot.reference)
        commit.commit(timeout=30, retry=None)
