"""Read-only, projected evidence for the hourly V3 Home census."""

from google.cloud.firestore_v1.base_query import FieldFilter

MAX_BUILDERS = 512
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
        .select(['deleted', 'status', 'pre_pairing_quarantined'])
        .limit(MAX_CARDS + 1)
        .stream(retry=None, timeout=5)
    )
