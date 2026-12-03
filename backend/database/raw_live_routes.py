"""Durable destination and committed object identities for live custody packs."""

import hashlib

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config.record_wal_storage import canonical_regional_bucket
from database._client import get_firestore_client
from database.conversation_tombstones import COLLECTION as TOMBSTONES
from database.legal_holds import external_write_fence


def _routes(uid):
    return get_firestore_client().collection('users').document(uid).collection('raw_live_routes')


def _route(uid, path):
    return _routes(uid).document(hashlib.sha256(path.removesuffix('.enc').encode()).hexdigest())


def reserve(uid, cid, path, choose_bucket):
    client = get_firestore_client()
    ref = _route(uid, path)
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


def publish(uid, cid, receipt):
    client = get_firestore_client()
    ref = _route(uid, receipt['path'])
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
            tx.update(ref, {'published_for': cid, 'receipt': receipt})

    commit(client.transaction())


def receipt_for_path(uid, path, *, timeout):
    if not canonical_regional_bucket():
        return None
    row = _route(uid, path).get(timeout=timeout, retry=None).to_dict() or {}
    return row.get('receipt') if row.get('path') == path else None


def committed_receipts(uid, cid, *, limit, timeout):
    return (
        snapshot.get('receipt')
        for snapshot in _routes(uid)
        .where(filter=FieldFilter('published_for', '==', cid))
        .select(('receipt',))
        .limit(limit)
        .stream(timeout=timeout, retry=None)
    )


def delete_conversation_routes(uid, cid):
    routes = _routes(uid).where(filter=FieldFilter('conversation_id', '==', cid))
    while batch := list(routes.limit(200).stream(timeout=30, retry=None)):
        commit = get_firestore_client().batch()
        for snapshot in batch:
            commit.delete(snapshot.reference)
        commit.commit(timeout=30, retry=None)
