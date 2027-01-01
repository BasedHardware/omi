"""Bound owner-level checks of released facts before loading individual speech evidence."""

from datetime import datetime, timezone


def flagged(uid, *, client, tasks=False):
    """Resolve sparse removals by ID, including cards backed by a withdrawn recording."""
    from google.cloud.firestore_v1.base_query import FieldFilter, Or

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


def clean_account(uid, *, client=None, budget=None, markers_checked=False):
    """Only an empty, complete set of sparse probes can replace per-source verification.

    A caller that already checked all direct markers still needs to rule out a
    marked backing recording. A pooled quote or cached page has no such proof.
    """
    from google.api_core.exceptions import GoogleAPICallError, RetryError
    from google.cloud.firestore_v1.base_query import FieldFilter, Or
    from database import _client
    from database.conversation_disclosure import WITHDRAWAL_FIELDS
    from database.recording_cuts import SEND_BLOCKED
    from models.pre_pairing_quarantine import QUARANTINE_REASON

    if budget is not None and budget.remaining_documents < 10:
        return False

    def probe(query, limit=1):
        timeout = min(2.0, budget.rpc_timeout()) if budget else 2.0
        result = list(query.select([]).limit(limit).stream(timeout=timeout, retry=None))
        if budget:
            budget.charge(max(1, len(result)))
        return result

    try:
        client = client if client is not None else _client.get_firestore_client()
        user = client.collection('users').document(uid)
        coll = user.collection('conversations')
        filters = [
            FieldFilter(key, '==', True)
            for key in ('deleted', *WITHDRAWAL_FIELDS, 'is_locked', 'pre_pairing_quarantined', '_v3_unreadable')
        ]
        filters.extend(
            (
                FieldFilter('home_hidden_reason', '==', QUARANTINE_REASON),
                FieldFilter('capture_time_trust', '==', 'untrusted'),
                FieldFilter('_recovery_transcript_decoded', '==', False),
            )
        )
        # Separate range queries avoid excluding documents missing a sibling field.
        for condition in (
            Or(filters),
            FieldFilter('v3_owner_deleted', '>=', datetime.min.replace(tzinfo=timezone.utc)),
            FieldFilter('sync_merged_into', '>', ''),
            FieldFilter('v3_claims_transferred_to', '>', ''),
            FieldFilter('external_data.merge_metadata.source_details', '!=', []),
            FieldFilter('deleted_spans', '!=', []),
            FieldFilter(SEND_BLOCKED, '!=', []),
        ):
            if probe(coll.where(filter=condition)):
                return False
        markers = probe(user.collection('deleted_conversations'), 2 if markers_checked else 1)
        if not markers:
            return True
        if not markers_checked or len(markers) > 1:
            return False
        return not probe(coll.where(filter=FieldFilter('v3_recording_ids', 'array_contains', markers[0].id)))
    except (GoogleAPICallError, RetryError, TimeoutError, ValueError, NotImplementedError, AttributeError, TypeError):
        return False
