"""Read committed live-custody addresses without loading the write and purge paths."""

import hashlib
from datetime import datetime, timedelta, timezone

from google.cloud import firestore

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
        .where(filter=firestore.FieldFilter('published_for', '==', cid))
        .select(('receipt',))
        .limit(limit)
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    ]


def reservation_active(snapshot):
    # Prefer Firestore's own clock. Missing creation metadata cannot prove a reservation stale.
    created = snapshot.create_time
    return created is None or (snapshot.read_time or datetime.now(timezone.utc)) - created <= timedelta(minutes=5)


def pending_route_ids(uid, cid, *, limit, transaction=None, firestore_client=None):
    """Return up to limit active Listen reservations, skipping stale ones without hiding fresh rows."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    query = route_collection(client, uid).where(filter=firestore.FieldFilter('pending_for', '==', cid)).select(())
    # Page past crashed writers in batches even when a single active reservation would block repair.
    page_size = 64
    active = set()
    while True:
        page = list(query.limit(page_size).stream(transaction=transaction, timeout=10, retry=FIRESTORE_NO_RETRY))
        for snapshot in page:
            if reservation_active(snapshot):
                active.add(snapshot.id)
                if len(active) == limit:
                    return active
        if len(page) < page_size:
            return active
        query = query.start_after(page[-1])


def committed_and_pending_routes(uid, cid, *, limit, timeout):
    """One read for both sets. A route without a receipt was reserved regionally and never published."""
    either = firestore.Or(
        [firestore.FieldFilter('published_for', '==', cid), firestore.FieldFilter('pending_for', '==', cid)]
    )
    return [
        snapshot.to_dict()
        for snapshot in route_collection(get_firestore_client(), uid)
        .where(filter=either)
        .select(('path', 'receipt'))
        .limit(limit)
        .stream(timeout=timeout, retry=FIRESTORE_NO_RETRY)
    ]
