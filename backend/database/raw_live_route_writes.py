"""Reserve, publish and erase raw-live custody routes with the existing owner fences."""

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.record_wal_storage import raw_live_regional_bucket
from database._client import get_firestore_client
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.legal_holds import DestructiveGateTakeover, audio_purge_authority, external_write_fence
from database.raw_live_routes import route_ref, route_collection


def existing_for_merge(uid, path, private_bucket):
    """Honor destinations reserved by older merge workers without creating or publishing a route."""
    row = route_ref(get_firestore_client(), uid, path).get(timeout=3, retry=None).to_dict()
    if row is None:
        return {'bucket': private_bucket}
    if row['path'] != path:
        raise ValueError('raw-live reservation protection changed')
    if row['bucket'] != private_bucket and not row.get('receipt'):
        raise ValueError('regional merge destination has no committed receipt')
    return row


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
            # Private reservations never publish. Their Listen writer token tracks the hold.
            # Always marked, never behind a recovery switch: conversation merges wait on it.
            if row['bucket'] == raw_live_regional_bucket():
                row['pending_for'] = cid
            tx.create(ref, row)
            return row

    return commit(client.transaction())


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
            tx.update(ref, {'published_for': cid, 'receipt': receipt, 'pending_for': firestore.DELETE_FIELD})

    commit(client.transaction())


def delete_conversation_routes(uid, cid):
    client = get_firestore_client()
    routes = route_collection(client, uid).where(filter=FieldFilter('conversation_id', '==', cid))
    authority = audio_purge_authority()

    @firestore.transactional
    def remove(tx, rows, owner):
        if owner.uid != uid:
            raise DestructiveGateTakeover('route deletion changed audio gate owner')
        owner.fence(tx)
        for snapshot in rows:
            tx.delete(snapshot.reference)

    while batch := list(routes.limit(200).stream(timeout=30, retry=None)):
        if authority is not None:
            remove(client.transaction(), batch, authority)
            continue
        commit = client.batch()
        for snapshot in batch:
            commit.delete(snapshot.reference)
        commit.commit(timeout=30, retry=None)
