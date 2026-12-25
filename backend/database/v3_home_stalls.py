"""Read-only, projected evidence for the hourly V3 Home census."""

from google.cloud.firestore_v1.base_query import FieldFilter

MAX_BUILDERS = 512
MAX_SET_ASIDE_BUILDERS = 256
MAX_SET_ASIDE_RECORDINGS = 2048
MAX_CARDS = 16
MAX_ARRIVALS = 4


def blocked_builders(client):
    return list(
        client.collection_group('conversation_v3_leases')
        .where(filter=FieldFilter('v3_blocked_reason', '>', ''))
        .select(['v3_blocked_reason'])
        .limit(MAX_BUILDERS + 1)
        .stream(retry=None, timeout=10)
    )


def set_aside_builders(client):
    # Final commits clear the block reason but can leave active holds on the same lease.
    return list(
        client.collection_group('conversation_v3_leases')
        .where(filter=FieldFilter('v3_size_quarantine', '!=', []))
        .select(['v3_size_quarantine', 'v3_size_quarantine_at', 'v3_set_aside_reason'])
        .limit(MAX_SET_ASIDE_BUILDERS + 1)
        .stream(retry=None, timeout=10)
    )


def held_recordings(client, uid, ids):
    coll = client.collection('users').document(uid).collection('conversations')
    return list(
        client.get_all(
            [coll.document(rid) for rid in ids],
            field_paths=['v3_pending', 'v3_pending_since', 'source', 'recording'],
            retry=None,
            timeout=5,
        )
    )


def pending_edge(client, uid, newest):
    return list(
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('source', '==', 'omi'))
        .where(filter=FieldFilter('recording', '==', True))
        .where(filter=FieldFilter('v3_pending', '==', True))
        .order_by('v3_pending_since', direction='DESCENDING' if newest else 'ASCENDING')
        .select(['v3_pending_since'])
        .limit(MAX_ARRIVALS + 1 if newest else 1)
        .stream(retry=None, timeout=5)
    )


def recent_cards(client, uid, cutoff):
    return list(
        client.collection('users')
        .document(uid)
        .collection('conversations')
        .where(filter=FieldFilter('source', '==', 'omi'))
        .where(filter=FieldFilter('v3_derived', '==', True))
        .where(filter=FieldFilter('home_hidden', '==', False))
        .where(filter=FieldFilter('discarded', '==', False))
        .where(filter=FieldFilter('created_at', '>', cutoff))
        .select(
            [
                'deleted',
                'status',
                'pre_pairing_quarantined',
                'relevance_decision.verdict',
                'relevance_decision.decided_by',
                'relevance_decision.reason',
                'sync_relevance_user_kept',
                'has_photos',
                'starred',
                'folder_user_set',
            ]
        )
        .limit(MAX_CARDS + 1)
        .stream(retry=None, timeout=5)
    )
