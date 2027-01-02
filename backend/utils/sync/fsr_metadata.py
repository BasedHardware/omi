"""Live metadata reads for sync decisions that never consume photos or text.

These reads are deliberately not cached: redirect/deletion/cleanup revisions
must be checked again after external bridge effects, including audio copying.
"""

from typing import Any

from prometheus_client import Counter

from config import sync_operation_snapshot
from config.firestore_read_levers import lever_enabled
from database.firestore_read_metrics import (
    FirestoreReadOutcome,
    FirestoreReadSite,
    record_document_read,
)
from models.finalization_owner import ENGINE_FIELD, EPOCH_FIELD

READS = Counter(
    'omi_sync_backfill_metadata_reads_total',
    'Sync metadata-only reads, without conversation photo hydration',
    ['operation'],
)

BRIDGE_FIELDS = [
    ENGINE_FIELD,
    EPOCH_FIELD,
    'sync_bridge_pending',
    'id',
    'deleted',
    'sync_merged_into',
    'sync_merged_from',
    'smart_merge.role',
    'sync_content_revision',
    'sync_bridge_cleaned_revision',
    'sync_bridge_audio_target',
    'private_cloud_sync_enabled',
]
PROVENANCE_FIELDS = [
    'id',
    'client_device_id',
    'started_at',
    'finished_at',
    'record_lane_owner',
    'closed_batch_lease_review_at',
    'source',
    'status',
    'uses_custom_stt',
    'deleted',
]


def read_metadata(database: Any, uid: str, conversation_id: str, *, operation: str) -> dict | None:
    if not lever_enabled('backfill_task_reads', uid):
        return database.get_conversation(uid, conversation_id)
    fields = BRIDGE_FIELDS if operation == 'bridge' else PROVENANCE_FIELDS
    row = database.get_conversation_raw_snapshot(uid, conversation_id, field_paths=fields)
    READS.labels(operation=operation).inc()
    # Existence and truthiness must agree even for a legacy document without
    # the stored id field. No caller uses this synthesized id for routing.
    if row is not None:
        row.setdefault('id', conversation_id)
    return row


def read_bridge_target(database: Any, uid: str, target_id: str, *, wait_only: bool) -> dict[str, Any] | None:
    """Keep both live reads. An open target can only refuse assignment or defer.

    A processing target can still establish overlap, so only the final wait
    decision may use its header. Completed rows require Home projection, and
    decoding a pointer or enhanced record may turn the target into a miss.
    Hydrate those cases from this same document version.
    """
    if not sync_operation_snapshot.enabled() or not lever_enabled('backfill_task_reads', uid):
        return database.get_conversation(uid, target_id)
    client = database.get_firestore_client()
    snapshot = client.collection('users').document(uid).collection('conversations').document(target_id).get()
    # get_conversation only counts a document when it fetches it itself.
    record_document_read(
        FirestoreReadSite.UNATTRIBUTED, FirestoreReadOutcome.HIT if snapshot.exists else FirestoreReadOutcome.MISS
    )
    row: dict[str, Any] | None = snapshot.to_dict()
    if row is None:
        return None
    status = row.get('status')
    if (
        (status == 'in_progress' or (wait_only and status == 'processing'))
        and row.get('id', target_id) == target_id
        and row.get('owner_uid', uid) == uid
        and row.get('data_protection_level') in (None, 'standard')
        and not isinstance(row.get('transcript_segments'), dict)
    ):
        READS.labels(operation='bridge_wait' if wait_only else 'bridge_open').inc()
        # Presence matters for the legacy Python owner fence, including a
        # stored null epoch. Never manufacture absent fields.
        return {key: row[key] for key in ('status', 'deleted', ENGINE_FIELD, EPOCH_FIELD) if key in row}
    return database.get_conversation(uid, target_id, source_snapshot=snapshot, firestore_client=client)
