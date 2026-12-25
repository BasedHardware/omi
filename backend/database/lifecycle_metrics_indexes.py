"""Pure index declarations for lifecycle alarm samplers and minimal CI."""

from database.firestore_query_types import FirestoreIndexField, FirestoreIndexRequirement

# Firestore readiness copies the index registry without the runtime config package.
RETAINED_AT = 'retained_without_transcription_at'


def _index(name, collection, *fields, scope='COLLECTION'):
    return FirestoreIndexRequirement(
        name,
        collection,
        scope,
        tuple(FirestoreIndexField(field, order='ASCENDING') for field in (*fields, '__name__')),
    )


INDEX_REQUIREMENTS = (
    _index('retained_stock', 'conversations', 'status', RETAINED_AT, scope='COLLECTION_GROUP'),
    _index('retained_aged_stock', 'conversations', 'status', 'finished_at', RETAINED_AT, scope='COLLECTION_GROUP'),
    _index(
        'retained_closed_stock',
        'conversations',
        'status',
        'record_audio_closed',
        'finished_at',
        RETAINED_AT,
        scope='COLLECTION_GROUP',
    ),
    _index('vector_repair_live_depth', 'memory_outbox', 'event_type', 'status', scope='COLLECTION_GROUP'),
    _index('privacy_deleted_account_deadline', 'batch_privacy_late_sweeps', 'reason', 'changed_at'),
    _index('enrichment_summary_repair_stock', 'sync_reprocess_outbox', 'summary_repair', 'due_at'),
    _index('enrichment_active_cohort', 'sync_reprocess_outbox', 'dormant', 'first_pending_at'),
    _index('enrichment_lane_stock', 'sync_reprocess_outbox', 'summary_lane', 'due_at'),
    _index('finalization_byok_entry_cohort', 'conversation_finalization_jobs', 'status', 'blocked_byok_at'),
)
