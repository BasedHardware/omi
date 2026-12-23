"""Read committed live-custody addresses without loading the write and purge paths."""

import hashlib

from google.cloud.firestore_v1.base_query import FieldFilter, Or

from config.record_wal_storage import canonical_regional_bucket
from database._client import get_firestore_client
from database.firestore_retry import FIRESTORE_NO_RETRY


def route_collection(client, uid):
    return client.collection('users').document(uid).collection('raw_live_routes')


def route_ref(client, uid, path):
    return route_collection(client, uid).document(hashlib.sha256(path.removesuffix('.enc').encode()).hexdigest())


def receipt_for_path(uid, path, *, timeout):
    if not canonical_regional_bucket():
        return None
    row = route_ref(get_firestore_client(), uid, path).get(timeout=timeout, retry=None).to_dict() or {}
    return row.get('receipt') if row.get('path') == path else None


def committed_receipts(uid, cid, *, limit, timeout):
    # Drain the bounded query before per-object GCS reads can exhaust its RPC deadline.
    return [
        snapshot.get('receipt')
        for snapshot in route_collection(get_firestore_client(), uid)
        .where(filter=FieldFilter('published_for', '==', cid))
        .select(('receipt',))
        .limit(limit)
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    ]


def committed_and_pending_routes(uid, cid, *, limit, timeout):
    """One read for both sets. A route without a receipt was reserved regionally, at ``reserved_at``, and never published."""
    either = Or([FieldFilter('published_for', '==', cid), FieldFilter('pending_for', '==', cid)])
    return [
        {**snapshot.to_dict(), 'reserved_at': snapshot.create_time}
        for snapshot in route_collection(get_firestore_client(), uid)
        .where(filter=either)
        .select(('path', 'receipt'))
        .limit(limit)
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    ]
