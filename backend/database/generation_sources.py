"""Bound owner-level checks of released facts before loading individual speech evidence."""

from datetime import datetime, timezone

from google.cloud.firestore_v1.base_query import FieldFilter, Or


def flagged(uid, *, client, tasks=False):
    """Resolve sparse removals by ID, including cards backed by a withdrawn recording."""
    fields = [
        'deleted',
        'is_deleted',
        'v3_owner_deleted',
        'v3_audio_erased',
        'v3_text_erased',
        'v3_recording_text_erased',
        'v3_audio_purge_pending',
        'pre_pairing_quarantined',
    ]
    if tasks:
        fields.extend(('is_locked', 'processing_deferred'))
    filters = [FieldFilter(field, '==', True) for field in fields]
    # Inequality filters order by their field, which would exclude sparse siblings in an OR.
    ranges = [
        FieldFilter('v3_owner_deleted', '>=', datetime.min.replace(tzinfo=timezone.utc)),
        FieldFilter('sync_merged_into', '>', ''),
        FieldFilter('v3_claims_transferred_to', '>', ''),
    ]
    user = client.collection('users').document(uid)
    coll = user.collection('conversations')
    markers = user.collection('deleted_conversations')
    blocked = set()
    # A complete small result fits in a single reverse lookup. An overflow requires the direct path.
    for query in (markers, coll.where(filter=Or(filters)), *(coll.where(filter=f) for f in ranges)):
        blocked.update(doc.id for doc in query.select([]).limit(31).stream(retry=None, timeout=2.0))
        if len(blocked) > 30:
            return None
    if blocked:
        linked = coll.where(filter=FieldFilter('v3_recording_ids', 'array_contains_any', sorted(blocked)))
        cards = list(linked.select([]).limit(31).stream(retry=None, timeout=2.0))
        if len(cards) > 30:
            return None
        blocked.update(doc.id for doc in cards)
    return blocked
