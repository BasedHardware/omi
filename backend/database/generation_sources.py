"""Bound owner-level checks of released facts before loading individual speech evidence."""

from database.conversation_disclosure import WITHDRAWAL_FIELDS


def flagged(uid, *, client, tasks=False):
    """Resolve sparse removals by ID, including cards backed by a withdrawn recording."""
    from google.cloud.firestore_v1.base_query import FieldFilter, Or

    fields = [
        'deleted',
        'pre_pairing_quarantined',
    ]
    if tasks:
        fields.extend(('is_locked', 'processing_deferred'))
    filters = [FieldFilter(field, '==', True) for field in fields]
    # Inequality filters order by their field, which would exclude sparse siblings in an OR.
    ranges = [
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
    for field in WITHDRAWAL_FIELDS:
        query = coll.where(filter=FieldFilter(field, '!=', False))
        hits = list(query.select([field]).limit(31).stream(retry=None, timeout=2.0))
        blocked.update(hit.id for hit in hits if (hit.to_dict() or {}).get(field))
        if len(hits) > 30 or len(blocked) > 30:
            return None
    if blocked:
        linked = coll.where(filter=FieldFilter('v3_recording_ids', 'array_contains_any', sorted(blocked)))
        cards = list(linked.select([]).limit(31).stream(retry=None, timeout=2.0))
        if len(cards) > 30:
            return None
        blocked.update(doc.id for doc in cards)
    return blocked


def clean_account(uid, *, client=None, budget=None, raise_on_unavailable=False):
    """A cache with no source IDs requires a completely clear account."""
    return sparse_sources(uid, client=client, budget=budget, raise_on_unavailable=raise_on_unavailable) == set()


def sparse_sources(uid, *, client=None, budget=None, raise_on_unavailable=False):
    """Return IDs needing direct verification, or None if the whole page needs it.

    Markers can affect unrelated cards through claims, aliases or duplicate speech.
    The owner recap list can also isolate withdrawn recordings by reverse lookup.
    """
    from google.api_core.exceptions import GoogleAPICallError, RetryError
    from google.cloud.firestore_v1.base_query import FieldFilter, Or
    from database import _client
    from database.recording_cuts import SEND_BLOCKED
    from models.pre_pairing_quarantine import QUARANTINE_REASON

    cap = 30
    if budget is not None and budget.remaining_documents < 13:
        return None

    def probe(query, fields=(), limit=1):
        timeout = min(2.0, budget.rpc_timeout()) if budget else 2.0
        result = list(query.select(list(fields)).limit(limit).stream(timeout=timeout, retry=None))
        if budget:
            budget.charge(max(1, len(result)))
        return result

    try:
        client = client if client is not None else _client.get_firestore_client()
        user = client.collection('users').document(uid)
        coll = user.collection('conversations')
        if probe(user.collection('deleted_conversations')):
            return None
        filters = [
            FieldFilter('deleted', '==', True),
            FieldFilter('is_locked', '==', True),
            FieldFilter('pre_pairing_quarantined', '==', True),
            FieldFilter('_v3_unreadable', '==', True),
            FieldFilter('home_hidden_reason', '==', QUARANTINE_REASON),
            FieldFilter('capture_time_trust', '==', 'untrusted'),
            FieldFilter('_recovery_transcript_decoded', '==', False),
        ]
        # Separate inequalities avoid excluding documents missing a sibling field.
        for condition in (
            FieldFilter('external_data.merge_metadata.source_details', '!=', []),
            FieldFilter('deleted_spans', '!=', []),
            FieldFilter(SEND_BLOCKED, '!=', []),
        ):
            if probe(coll.where(filter=condition)):
                return None
        # Both a timestamp and True withdraw a recording. Explicit nulls are
        # harmless, but a truncated response cannot prove absence.
        affected = set()
        for field in WITHDRAWAL_FIELDS:
            hits = probe(coll.where(filter=FieldFilter(field, '!=', False)), [field], cap + 1)
            affected.update(hit.id for hit in hits if (hit.to_dict() or {}).get(field))
            if len(hits) > cap or len(affected) > cap:
                return None
            if affected and getattr(budget, 'route', None) != 'daily_summaries':
                return None
        hits = probe(
            coll.where(filter=Or(filters)),
            [
                'is_locked',
                'deleted',
                'pre_pairing_quarantined',
                '_v3_unreadable',
                'home_hidden_reason',
                'capture_time_trust',
                '_recovery_transcript_decoded',
            ],
            cap + 1,
        )
        for hit in hits:
            row = hit.to_dict() or {}
            if (
                not (row.get('is_locked') or row.get('deleted'))
                or row.get('pre_pairing_quarantined')
                or row.get('_v3_unreadable')
                or row.get('home_hidden_reason') == QUARANTINE_REASON
                or row.get('capture_time_trust') == 'untrusted'
                or row.get('_recovery_transcript_decoded') is False
            ):
                return None
            affected.add(hit.id)
        for condition in (FieldFilter('sync_merged_into', '>', ''), FieldFilter('v3_claims_transferred_to', '>', '')):
            affected.update(doc.id for doc in probe(coll.where(filter=condition), limit=cap + 1))
            if len(affected) > cap:
                return None
        if affected:
            linked = coll.where(filter=FieldFilter('v3_recording_ids', 'array_contains_any', sorted(affected)))
            affected.update(doc.id for doc in probe(linked, limit=cap + 1))
        return affected if len(affected) <= cap else None
    except (GoogleAPICallError, RetryError, TimeoutError) as exc:
        if raise_on_unavailable:
            from database.conversation_markers import ConversationMarkersUnavailable

            raise ConversationMarkersUnavailable('Source check unavailable') from exc
        return None
    except (ValueError, NotImplementedError, AttributeError, TypeError):
        return None
