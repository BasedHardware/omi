"""Owner-scoped history references and counts, never decrypted content scans."""

from hashlib import sha256

from database._client import get_firestore_client

COLLECTIONS = ('conversations', 'action_items', 'people', 'memory_items')


def history_collection(uid, collection, *, firestore_client=None):
    # Deferred: conversations imports dream_store -> dream_history, and import-isolated
    # database tests stub the models package.
    from models.agent_refs import canonical_collection

    collection = canonical_collection(collection)
    if collection not in COLLECTIONS:
        raise ValueError('dream_history_collection')
    database = firestore_client if firestore_client is not None else get_firestore_client()
    return database.collection('users').document(uid).collection(collection)


def history_page(uid, collection, *, after=None, limit=40, firestore_client=None):
    source = history_collection(uid, collection, firestore_client=firestore_client)
    query = source.order_by('__name__').select(['id'])
    if after:
        query = query.start_after({'__name__': source.document(after)})
    return [snapshot.id for snapshot in query.limit(max(1, min(limit, 40))).stream(timeout=3)]


def history_count(uid, collection, *, firestore_client=None):
    return int(
        history_collection(uid, collection, firestore_client=firestore_client).count().get(timeout=3)[0][0].value
    )


def review_id(ref):
    return sha256(ref.encode()).hexdigest()
