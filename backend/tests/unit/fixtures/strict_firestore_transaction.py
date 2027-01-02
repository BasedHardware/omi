"""Narrow Firestore transaction fixture for ordering-sensitive unit tests.

This fixture models document-reference ``get(transaction=...)`` plus transaction
``create``, ``set``, ``update`` and ``delete``, plus the emulator-proven People
generation merge increment. It enforces Firestore's rule that every
transactional read must occur before the first transactional write.

Parent reference navigation preserves the owning store and performs no IO.

It also supports the direct-document is_locked projection used at dispatch,
and equality-only, document-id projections with a positive limit,
proven by daily_memory_sweep_emulator_test.py for legacy window fence admission.
Live V3 undo also uses a bounded conversation_id projection of linked tasks.
Projected client BatchGet of folder membership is covered by
test_folder_delete_concurrency_emulator.py; all of its reads obey the same
read-before-write rule. BatchGet does not promise request-order results.
Finalization admission's transaction-bound ``photos.limit(1)`` existence probe is
modelled as a read: a finish that reaches it after a write is rejected.
Transaction deletes are proven by test_recurring_voice_privacy_firestore.py:
removed profiles must disappear rather than leave documents outside TTL.
It also models the app-review config document's top-level merge write, which
backs the lifecycle persistence boundary. It deliberately does not model other
queries, standalone deletes, commit/rollback visibility, or retry and
contention semantics. Extend it only when an incident proves that one of those
boundaries needs a hermetic guard.

As fixture-integrity policy, a transaction accepts references created by its
own ``StrictFirestore`` instance only. This prevents accidental mixing of
unrelated in-memory stores; it is not a claim about Firestore client identity.
"""

from __future__ import annotations

from copy import copy, deepcopy
from datetime import datetime, timedelta, timezone
from threading import RLock
from types import SimpleNamespace
from typing import Any

from google.cloud.firestore_v1.base_query import FieldFilter, Or
from google.cloud.firestore_v1.transforms import SERVER_TIMESTAMP, ArrayUnion, Increment
from google.cloud.firestore_v1.field_path import FieldPath

from database.firestore_retry import FIRESTORE_NO_RETRY
from config.record_wal_duplicate import AUDIO_PURGE_CUSTODY_FIELDS
from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, WITHHELD_FIELDS


class ReadAfterWriteError(RuntimeError):
    """Raised when a transaction performs a read after staging a write."""


class ForeignTransactionError(ValueError):
    """Raised when fixture policy forbids mixing transaction and reference stores."""


class UnsupportedFirestoreOperationError(NotImplementedError):
    """Raised for a Firestore operation this narrow fixture does not model."""


class InvalidFirestoreValueError(ValueError):
    """Raised for a value Firestore rejects with InvalidArgument (an array directly inside an array)."""


def _assert_storable(value: Any, *, in_array: bool = False) -> None:
    if isinstance(value, (list, tuple)):
        if in_array:
            raise InvalidFirestoreValueError('Firestore cannot store an array directly inside an array')
        for item in value:
            _assert_storable(item, in_array=True)
    elif isinstance(value, dict):
        for item in value.values():
            _assert_storable(item)


_STT_DISPATCH_FIELDS = [
    'wipe_status',
    'deleted',
    'sync_merged_into',
    'v3_audio_purge_pending',
    'v3_audio_erased',
    'deleted_spans',
    'claims',
]


_MOBILE_LATE_FIELDS = [
    'mobile_late_claim',
    'mobile_late_upload',
    'conversation_id',
    'lifecycle_phase',
    'listen_producer_token',
    'job_id',
    'status',
    'usage_committed_at',
    'usage_committed_seconds',
    'allowance_billed_seconds',
]

# A card's delete reads only these fields of its recordings (recording_cuts.plan_cut).
_CUT_FIELDS = [
    'recording',
    'status',
    'claims',
    'deleted_spans',
    'record_lane_owner',
    'sync_live_target',
    'capture_evidence.origin',
    'send_blocked_spans',
    'v3_pending',
    'v3_backfill_run',
    'v3_backfill_deleted_copies',
    'v3_audio_purge_pending',
    'v3_audio_erased',
]

# An undo reads the marks of what its change names (review_change_sources.without_marked);
# test_early_recording_undo_emulator.py proves these reads.
_EARLY_RECORDING_FIELDS = (
    [*PAIRING_READ_FIELDS],
    [*PAIRING_READ_FIELDS, 'conversation_id'],
    [*WITHHELD_FIELDS],
)

_SUPPORTED_OPERATIONS = (
    'document get/create, transaction-bound document get, transaction create/set/update/delete, bounded equality id queries, '
    'app-review config merge writes, projected client folder-membership BatchGet, '
    'transaction-bound conversation photos.limit(1) existence probe, '
    'non-transactional document-id range limit(1) probe'
)


class StrictFirestoreSnapshot:
    def __init__(self, data: dict[str, Any] | None):
        self._data = deepcopy(data)
        self.exists = data is not None
        self.read_time = None
        self.reference: Any = None

    @property
    def id(self) -> str:
        return self._explicit_id if hasattr(self, '_explicit_id') else self.reference.id

    @id.setter
    def id(self, value: str) -> None:
        self._explicit_id = value

    def to_dict(self) -> dict[str, Any] | None:
        return deepcopy(self._data)


_MERGE_PART_FIELDS = [
    'deleted_spans',
    'send_blocked_spans',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'v3_recording_text_erased',
    'is_deleted',
    'v3_text_erased',
    'processing_deferred',
    'v3_owner_deleted',
    'v3_claims_transferred_to',
    'v3_recording_ids',
    'claims',
    'is_locked',
]
_OUTLINE_EVIDENCE = [
    'processing_tier',
    'deleted',
    'is_deleted',
    'v3_text_erased',
    'pre_pairing_quarantined',
    'home_hidden_reason',
    'is_locked',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'v3_recording_text_erased',
    'v3_owner_deleted',
    'deleted_spans',
    'send_blocked_spans',
]
_RECORDING_DISCLOSURE = [
    'id',
    'recording',
    'owner_uid',
    'deleted',
    'v3_pending',
    'is_deleted',
    'v3_owner_deleted',
    'v3_recording_text_erased',
    'v3_text_erased',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'v3_claims_transferred_to',
    'v3_recording_ids',
    'sync_merged_into',
    'sync_merged_from',
    'is_locked',
    'claims',
    'deleted_spans',
    'sync_content_revision',
    'has_sync_speech',
    'record_lane_owner',
    'sync_live_target',
    'send_blocked_spans',
    'pre_pairing_quarantined',
    'home_hidden_reason',
    'capture_time_trust',
    'v3_derived',
    'manual_end',
    'client_device_id',
    'device_key',
    'capture_device_key',
    'started_at',
    'finished_at',
    'early_recording_opened',
]

_GENERATION_DISCLOSURE = [
    *_RECORDING_DISCLOSURE,
    'is_deleted',
    'v3_owner_deleted',
    'v3_recording_text_erased',
    'v3_text_erased',
]

_VISIBILITY_MASKS = (
    ['pre_pairing_quarantined', 'home_hidden_reason', 'id'],
    ['pre_pairing_quarantined', 'home_hidden_reason', 'conversation_id', 'provenance'],
    [
        'pre_pairing_quarantined',
        'home_hidden_reason',
        'hidden',
        'suppressed',
        'promotion',
        'evidence',
        'source_conversation_id',
        'provenance',
    ],
    [
        'id',
        'folder_id',
        'discarded',
        'deleted',
        'dream_duplicate_of',
        'status',
        'pre_pairing_quarantined',
        'home_hidden_reason',
    ],
    ['id', 'kept_by_merge', 'sync_merged_into'],
)


def _field_mask(data: dict[str, Any], field_paths: list[str]) -> dict[str, Any]:
    """Firestore's field mask: each listed path, dotted ones nested, and nothing else."""
    masked: dict[str, Any] = {}
    for field in field_paths:
        *parents, leaf = field.split('.')
        source = data
        for part in parents:
            source = source.get(part) if isinstance(source, dict) else None
        if isinstance(source, dict) and leaf in source:
            target = masked
            for part in parents:
                target = target.setdefault(part, {})
            target[leaf] = source[leaf]
    return masked


class StrictFirestoreDocument:
    def __init__(self, database: StrictFirestore, path: tuple[str, ...]):
        self._database = database
        self.path = path

    @property
    def id(self) -> str:
        """The document's own id, as ``DocumentReference.id`` (e.g. the uid of ``users/{uid}``)."""
        return self.path[-1]

    @property
    def parent(self) -> StrictFirestoreCollection:
        """Navigate to the owning collection without reading or changing stores."""
        return StrictFirestoreCollection(self._database, self.path[:-1])

    def collection(self, name: str) -> StrictFirestoreCollection:
        return StrictFirestoreCollection(self._database, (*self.path, name))

    def get(
        self,
        transaction: StrictFirestoreTransaction | list[str] | None = None,
        *,
        field_paths: list[str] | None = None,
        timeout: float | None = None,
        retry: Any = None,
    ) -> StrictFirestoreSnapshot:
        # Real DocumentReference.get takes field_paths as its first positional
        # argument; accept a positional field_paths list here too.
        if isinstance(transaction, list) and field_paths is None:
            field_paths = transaction
            transaction = None
        # Callers on bounded-read boundaries (canonical apply control) pass
        # ``retry=None`` to disable the SDK's own retry deadline; model the kwarg.
        if timeout is not None:
            assert 0 < timeout <= 3
        if transaction is not None:
            transaction._assert_reference_belongs(self)
            transaction._assert_read_allowed()
        data = self._database.rows.get(self.path)
        if field_paths is not None and data is not None:
            # Additive v3 classification metadata uses the same field-mask
            # semantics as the already supported projection below.
            supported_field_paths = [field for field in field_paths if field != 'recording']
            if supported_field_paths not in (
                ['paywall_tests'],
                ['record_wal_handoff_present'],
                [field for field in _RECORDING_DISCLOSURE if field != 'recording'],
                [field for field in _GENERATION_DISCLOSURE if field != 'recording'],
                *_VISIBILITY_MASKS,
                [
                    'deleted',
                    'is_deleted',
                    'v3_owner_deleted',
                    'discarded',
                    'is_locked',
                    'backfilled',
                    'imported',
                    'sync_merged_into',
                    'home_hidden',
                    'hidden',
                    'home_content_invalidated',
                    'v3_audio_erased',
                    'v3_recording_text_erased',
                    'v3_text_erased',
                    'v3_audio_purge_pending',
                    'deleted_spans',
                    'send_blocked_spans',
                    'v3_silent_recovery',
                    'processing_tier',
                    'pre_pairing_quarantined',
                    'home_hidden_reason',
                    'data_protection_level',
                    'v3_manual_end',
                    'v3_manual_end_requested',
                    'v3_pending',
                    'sync_content_revision',
                    'v3_speech_landed_at',
                ],
                ['id'],
                ['retained_without_transcription_at'],
                ['stripe_checkout_state'],
                ['stripe_checkout_intent', 'stripe_customer_id'],
                ['subscription', 'stripe_checkout_state'],
                ['subscription', 'paid_since', 'first_week_trialing', 'first_week_pending_paid_start'],
                [
                    'subscription',
                    'stripe_checkout_state',
                    'paid_since',
                    'first_week_trialing',
                    'first_week_pending_paid_start',
                ],
                [
                    'record_background_stt_exposed',
                    'record_background_stt_late',
                    'deleted',
                    'discarded',
                    'record_lane_owner',
                    'record_audio_closed',
                    'record_audio_partial',
                ],
                ['processing_tier'],
                [
                    'deleted',
                    'is_deleted',
                    'v3_owner_deleted',
                    'v3_audio_erased',
                    'v3_recording_text_erased',
                    'v3_text_erased',
                    'v3_audio_purge_pending',
                    'pre_pairing_quarantined',
                    'sync_merged_into',
                    'v3_claims_transferred_to',
                    'v3_recording_ids',
                    'sync_content_revision',
                    'deleted_spans',
                    'send_blocked_spans',
                ],
                _OUTLINE_EVIDENCE,
                ['deleted_spans', 'send_blocked_spans'],
                _MERGE_PART_FIELDS,
                ['cloud_admission_grace', 'first_device_paired_at'],
                ['cloud_admission_grace', 'first_device_paired_at', 'pendant_use_by_v1'],
                ['deleted'],
                ['deleted', 'discarded', 'sync_merged_into'],
                ['action_item_refresh', 'structured.action_items', 'deleted', 'discarded', 'sync_relevance_user_kept'],
                ['sync_merged_into'],
                [
                    'deleted',
                    'sync_merged_into',
                    'v3_audio_erased',
                    'claims',
                    'v3_pending',
                    'v3_backfill_run',
                    'wal_duplicate_merge_target_v1',
                ],
                ['subscription'],
                ['subscription', 'stripe_renewal_state'],
                ['subscription', 'stripe_renewal_state', 'stripe_customer_id'],
                [
                    'subscription',
                    'stripe_renewal_state',
                    'stripe_customer_id',
                    'paid_since',
                    'first_week_trialing',
                    'first_week_pending_paid_start',
                ],
                ['subscription', 'stripe_renewal_state', 'subscription_promo'],
                ['stripe_customer_id', 'subscription', 'stripe_renewal_state', 'subscription_promo'],
                ['v3_recording_ids'],
                ['claims', 'deleted_spans', 'deleted', 'is_locked'],
                ['v3_manual_end', 'deleted', 'v3_finish_requested', 'v3_finalization_finish_observed_at'],
                [
                    'v3_process_pending',
                    'v3_process_attempts',
                    'deleted',
                    'is_locked',
                    'finalization_engine',
                    'finalization_owner_epoch',
                ],
                ['created_at', 'summary_blocked_reason'],
                ['uid', 'recording_session_id', 'live_continuation'],
                _MOBILE_LATE_FIELDS,
                _STT_DISPATCH_FIELDS,
                ["is_locked"],
                ['v3_memory_pending'],
                ['v3_memory_pending', 'finalization_engine', 'finalization_owner_epoch'],
                [
                    'v3_memory_pending',
                    'v3_memory_attempts',
                    'v3_memory_hash',
                    'finalization_engine',
                    'finalization_owner_epoch',
                ],
                [
                    'deleted',
                    'discarded',
                    'sync_merged_into',
                    'sync_content_revision',
                    'finalization_engine',
                    'finalization_owner_epoch',
                ],
                ["folder_id"],
                ['v3_pending'],
                ['v3_pending', 'v3_pending_since'],
                ["language"],
                ["private_cloud_sync_enabled"],
                ['data_protection_level', 'private_cloud_sync_enabled'],
                [
                    'private_cloud_sync_enabled',
                    'deleted',
                    'deletion_requested_at',
                    'speaker_auto_enroll_privacy_version',
                ],
                ['uses_custom_stt', 'private_cloud_sync_enabled', 'data_protection_level'],
                [
                    'uses_custom_stt',
                    'private_cloud_sync_enabled',
                    'data_protection_level',
                    'retained_without_transcription_at',
                ],
                ['owner_id', 'content_id', 'wal_overlap_repair', 'archive_cut', 'coalesce_target'],
                ['discarded', 'deleted', 'sync_merged_into'],
                [
                    'deleted',
                    'discarded',
                    'sync_merged_into',
                    'sync_content_revision',
                    'finalization_engine',
                    'finalization_owner_epoch',
                ],
                [
                    'deleted',
                    'discarded',
                    'sync_merged_into',
                    'sync_content_revision',
                    'finalization_engine',
                    'finalization_owner_epoch',
                    'finalization_job_id',
                    'finalization_revision',
                ],
                ['external_data', 'created_at', 'deleted', 'sync_merged_from', 'status'],
                ['external_data', 'created_at', 'deleted', 'sync_merged_from', 'status', 'sync_batch_session_id'],
                [
                    'external_data',
                    'created_at',
                    'started_at',
                    'deleted',
                    'sync_merged_from',
                    'sync_merged_into',
                    'unresolved_source_ids',
                    'transcript_corrections_moved_to',
                    'status',
                    'merge_target_job_id',
                    'sync_batch_session_id',
                    'claims',
                    'finished_at',
                    'v3_derived',
                    'v3_recording_ids',
                    'recording_pieces',
                    'v3_claims_transferred_to',
                ],
                _CUT_FIELDS[1:],  # 'recording' is filtered out above
                ['sync_batch_session_id'],
                [
                    'discarded',
                    'deleted',
                    'sync_merged_into',
                    'relevance_decision',
                    'sync_relevance_user_kept',
                    'has_photos',
                    'photos',
                    'user_title',
                    'starred',
                    'folder_user_set',
                ],
                [
                    'discarded',
                    'deleted',
                    'sync_merged_into',
                    'relevance_decision',
                    'sync_relevance_user_kept',
                    'has_photos',
                    'photos',
                    'user_title',
                    'starred',
                    'folder_user_set',
                    'record_lane_owner',
                    'record_projection_revision',
                    'record_upload_failed',
                    'record_audio_partial',
                    'status',
                    'started_at',
                    'finished_at',
                    'structured',
                ],
                [
                    'discarded',
                    'deleted',
                    'sync_merged_into',
                    'relevance_decision',
                    'sync_relevance_user_kept',
                    'has_photos',
                    'photos',
                    'user_title',
                    'starred',
                    'folder_user_set',
                    'summary_blocked_reason',
                    'record_lane_owner',
                    'record_projection_revision',
                    'record_upload_failed',
                    'record_audio_partial',
                    'record_transcription_empty',
                    'episode_transcription_pending_at',
                    'server_batch_audio_closed',
                    'server_batch_audio_start',
                    'server_batch_audio_end',
                    'record_audio_closed',
                    'record_upload_sessions',
                    'status',
                    'started_at',
                    'finished_at',
                    'structured',
                ],
                ['started_at', 'finished_at', 'discarded', 'deleted', 'sync_merged_into'],
                [
                    'started_at',
                    'finished_at',
                    'discarded',
                    'deleted',
                    'sync_merged_into',
                    'recorded_start',
                    'recorded_end',
                    'last_speech_at',
                    'status',
                    'capture_evidence',
                    'relevance_decision',
                    'sync_relevance_user_kept',
                    'has_photos',
                    'photos',
                    'user_title',
                    'starred',
                    'folder_user_set',
                ],
                ['manual_speaker_assignments', 'manual_speaker_assignments_compressed'],
                [
                    'deleted',
                    'discarded',
                    'is_locked',
                    'manual_speaker_assignments',
                    'manual_speaker_assignments_compressed',
                ],
                # session_audio_purge_jobs.split_sources: the same, and what earlier merges passed on.
                ['deleted', 'sync_merged_into', 'unresolved_source_ids'],
                ['deleted', 'sync_merged_into'],
                [
                    'deleted',
                    'sync_merged_into',
                    'sync_content_revision',
                    'sync_bridge_cleaned_revision',
                    'sync_bridge_audio_target',
                    'sync_batch_session_id',
                    'merge_job_id',
                    'transcript_corrections_moved_to',
                    'smart_merge.role',
                    'private_cloud_sync_enabled',
                    'listen_audio_revision',
                    'listen_audio_writers',
                    'sync_audio_writers',
                    'sync_audio_upload_revision',
                    'record_upload_revision',
                    'record_upload_sessions',
                    'record_upload_failed',
                    'record_audio_removal_pending',
                    'record_wal_handoff_present',
                    'v3_audio_purge_pending',
                    'is_locked',
                    *AUDIO_PURGE_CUSTODY_FIELDS,
                ],
                # merged_sources.claim: where a listed merge source now belongs, and which recordings' use it proves.
                [
                    'claims',
                    'deleted',
                    'sync_merged_into',
                    'sync_merged_from',
                    'created_at',
                    'started_at',
                    'external_data',
                    'sync_batch_session_id',
                ],
                # conversation_idle_policy: the idle and operator title claims.
                [
                    'idle_backlog',
                    'structured.title',
                    'structured.title_provenance',
                    'deleted',
                    'home_hidden',
                    'home_hidden_reason',
                    'finished_at',
                ],
                # speech_profile_deletion: whether a merge has taken its source over.
                ['deleted', 'transcript_corrections_moved_to'],
                ['audio_files', 'deleted', 'v3_audio_erased'],
                *_EARLY_RECORDING_FIELDS,
            ):
                raise UnsupportedFirestoreOperationError(
                    "only privacy, folder membership, language, episode visibility and speaker-evidence projections "
                    "are supported"
                )
            data = _field_mask(data, field_paths)
        snapshot = StrictFirestoreSnapshot(data)
        snapshot.reference = self
        if data is not None and field_paths and 'sync_bridge_audio_target' in field_paths:
            # Bridge checkpoints can clear and restore identical data between two reads.
            snapshot.update_time = self._database.bridge_version(self.path)
        return snapshot

    def create(self, data: dict[str, Any]) -> None:
        _assert_storable(data)
        if self.path in self._database.rows:
            raise RuntimeError('document already exists')
        self._database.rows[self.path] = deepcopy(data)

    def delete(self, *args: Any, **kwargs: Any) -> None:
        raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')


class StrictFirestoreCollection:
    def __init__(self, database: StrictFirestore, path: tuple[str, ...]):
        self._database = database
        self._path = path

    @property
    def id(self) -> str:
        return self._path[-1]

    @property
    def parent(self) -> StrictFirestoreDocument | None:
        if len(self._path) == 1:
            return None
        return StrictFirestoreDocument(self._database, self._path[:-1])

    def document(self, name: str) -> StrictFirestoreDocument:
        return StrictFirestoreDocument(self._database, (*self._path, name))

    def select(self, fields):
        if self.id != 'deleted_conversations' or fields != []:
            raise UnsupportedFirestoreOperationError('unsupported projection')
        return StrictFirestoreIdQuery(self._database, self._path).select(())

    def where(
        self, *args: Any, filter: Any = None
    ) -> StrictFirestoreIdQuery | StrictFirestoreKeyRangeProbe | StrictSourceQuery:
        if args or filter is None:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        if isinstance(filter, Or):
            return StrictFirestoreIdQuery(self._database, self._path).where_any(filter)
        if isinstance(filter, FieldFilter) and filter.op_string in ('array_contains', 'array_contains_any'):
            return StrictSourceQuery(self, filter)
        if filter.field_path == '__name__':
            return StrictFirestoreKeyRangeProbe(self._database, self._path).where(filter=filter)
        return StrictFirestoreIdQuery(self._database, self._path).where(filter=filter)

    def limit(self, count: int) -> StrictFirestorePhotoProbe:
        # Finalization admission asks whether a conversation still has a legacy photo child.
        if self._path[-1] != 'photos' or len(self._path) % 2 == 0 or count != 1:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        return StrictFirestorePhotoProbe(self._database, self._path)

    def stream(self, *args: Any, **kwargs: Any) -> None:
        raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')


class StrictSourceQuery:
    """The listing projection and its merge-job guard, in document name order."""

    fields = (
        'sync_merged_from',
        'unresolved_source_ids',
        'v3_recording_ids',
        'external_data.merge_metadata.source_conversation_ids',
        'external_data.merge_metadata.earlier_source_ids',
        'external_data.merge_metadata.joined_source_ids',
    )
    mask = ['deleted', 'sync_merged_into', 'merge_job_id']

    def __init__(self, collection, predicate):
        self.collection = collection
        self.predicate = predicate
        self.guards = ()
        self.selected = False
        self.bound = None
        self.after = None
        path = collection._path
        self.jobs = path == ('conversation_finalization_jobs',) and predicate.field_path == 'conversation_ids'
        listing = (
            len(path) == 3
            and path[0] == 'users'
            and path[-1] == 'conversations'
            and predicate.field_path in self.fields
        )
        self.names = predicate.value if predicate.op_string == 'array_contains_any' else [predicate.value]
        if (
            not (self.jobs or listing)
            or not 1 <= len(self.names) <= 30
            or not all(isinstance(x, str) for x in self.names)
        ):
            raise UnsupportedFirestoreOperationError('unsupported array query')

    def where(self, *, filter):
        clause = filter.field_path, filter.value
        valid = (
            (not self.guards and clause[0] == 'uid' and isinstance(clause[1], str))
            or (len(self.guards) == 1 and clause == ('kind', 'conversation_merge'))
            or (len(self.guards) == 2 and clause in (('phase', 'held'), ('status', 'queued'), ('status', 'leased')))
        )
        if not self.jobs or self.bound or filter.op_string != '==' or not valid:
            raise UnsupportedFirestoreOperationError('unsupported merge guard')
        result = copy(self)
        result.guards = (*self.guards, clause)
        return result

    def select(self, fields):
        if self.jobs or self.selected or fields != self.mask:
            raise UnsupportedFirestoreOperationError('unsupported listing projection')
        result = copy(self)
        result.selected = True
        return result

    def limit(self, count):
        valid = (
            len(self.guards) == 3 and count == 1
            if self.jobs
            else self.selected and type(count) is int and 0 < count <= 20
        )
        if self.bound or type(count) is not int or not valid:
            raise UnsupportedFirestoreOperationError('unsupported listing limit')
        result = copy(self)
        result.bound = count
        return result

    def start_after(self, snapshot):
        if (
            self.jobs
            or not self.bound
            or snapshot.reference.parent._path != self.collection._path
            or snapshot.reference._database is not self.collection._database
        ):
            raise UnsupportedFirestoreOperationError('unsupported listing cursor')
        result = copy(self)
        result.after = snapshot.id
        return result

    def stream(self, *, transaction=None):
        if transaction is None or not self.bound:
            raise UnsupportedFirestoreOperationError('bounded transactional reads only')
        db = self.collection._database
        if transaction._database is not db:
            raise ForeignTransactionError('Firestore transaction and query must belong to the same store')
        transaction._assert_read_allowed()
        rows = []
        for path, data in sorted(db.rows.items()):
            if path[:-1] != self.collection._path or (self.after and path[-1] <= self.after):
                continue
            values = data
            for part in self.predicate.field_path.split('.'):
                values = values.get(part) if isinstance(values, dict) else None
            if not isinstance(values, list) or not any(name in values for name in self.names):
                continue
            if any(data.get(field) != expected for field, expected in self.guards):
                continue
            row = StrictFirestoreSnapshot(data if self.jobs else _field_mask(data, self.mask))
            row.reference = self.collection.document(path[-1])
            rows.append(row)
            if len(rows) == self.bound:
                break
        return iter(rows)


class StrictFirestorePhotoProbe:
    """Transaction-bound ``photos.limit(1)`` existence probe; it is a read, so it must precede writes."""

    def __init__(self, database: StrictFirestore, path: tuple[str, ...]):
        self._database = database
        self._path = path

    def stream(self, *, transaction: StrictFirestoreTransaction | None = None):
        if transaction is None:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        if transaction._database is not self._database:
            raise ForeignTransactionError('Firestore transaction and query must belong to the same store')
        transaction._assert_read_allowed()
        rows = [
            StrictFirestoreSnapshot(value)
            for path, value in sorted(self._database.rows.items())
            if path[:-1] == self._path
        ]
        return iter(rows[:1])


class StrictFirestoreKeyRangeProbe:
    """Non-transactional ``__name__ >= lo`` / ``__name__ < hi`` ``limit(1)`` probe on one collection.

    Bounds must be document references in the queried collection: Firestore
    rejects a bare string (``__key__ filter value must be a Key``, proven against
    the emulator for SCA-6365), so this double rejects one too.
    """

    def __init__(self, database: StrictFirestore, path: tuple[str, ...]):
        self._database = database
        self._path = path
        self._lower: str | None = None
        self._upper: str | None = None
        self._limit: int | None = None

    def _copy(self) -> StrictFirestoreKeyRangeProbe:
        result = StrictFirestoreKeyRangeProbe(self._database, self._path)
        result._lower, result._upper, result._limit = self._lower, self._upper, self._limit
        return result

    def where(self, *, filter: Any) -> StrictFirestoreKeyRangeProbe:
        value = filter.value
        if filter.field_path != '__name__' or filter.op_string not in ('>=', '<'):
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        if not isinstance(value, StrictFirestoreDocument):
            raise InvalidFirestoreValueError('__key__ filter value must be a Key')
        if value._database is not self._database or value.path[:-1] != self._path:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        result = self._copy()
        if filter.op_string == '>=':
            result._lower = value.id
        else:
            result._upper = value.id
        return result

    def limit(self, count: int) -> StrictFirestoreKeyRangeProbe:
        if count != 1:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        result = self._copy()
        result._limit = count
        return result

    def get(self, *, transaction: StrictFirestoreTransaction | None = None) -> list[StrictFirestoreSnapshot]:
        if transaction is not None or self._lower is None or self._upper is None or self._limit is None:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        rows = []
        # Document ids order by their UTF-8 bytes, which matches str order for these ASCII ids.
        for path, value in sorted(self._database.rows.items()):
            if path[:-1] == self._path and self._lower <= path[-1] < self._upper:
                snapshot = StrictFirestoreSnapshot(value)
                snapshot.reference = StrictFirestoreDocument(self._database, path)
                rows.append(snapshot)
        return rows[: self._limit]


class StrictFirestoreIdQuery:
    """Narrow existence query; no ordering, content projections, or unbounded scans."""

    def __init__(self, database: StrictFirestore, path: tuple[str, ...]):
        self._database = database
        self._path = path
        self._filters: tuple[tuple[str, str, Any], ...] = ()
        self._projection: tuple[str, ...] | None = None
        self._limit: int | None = None
        self._any: Or | None = None

    _after_id: str | None = None

    def order_by(self, field):
        if self._path[-1] != 'daily_summaries' or field != '__name__':
            raise UnsupportedFirestoreOperationError('unsupported order')
        return self._copy()

    def start_after(self, snapshot):
        if self._path[-1] != 'daily_summaries':
            raise UnsupportedFirestoreOperationError('unsupported cursor')
        result = self._copy()
        result._after_id = snapshot.reference.id
        return result

    def _copy(self) -> StrictFirestoreIdQuery:
        result = StrictFirestoreIdQuery(self._database, self._path)
        result._after_id = self._after_id
        result._any = self._any
        result._filters = self._filters
        result._projection = self._projection
        result._limit = self._limit
        return result

    def where(self, *, filter: Any) -> StrictFirestoreIdQuery:
        task_query = self._path[-1] == 'action_items' and filter.field_path == 'conversation_id'
        if filter.op_string != '==' and not (task_query and filter.op_string == 'in' and 1 <= len(filter.value) <= 30):
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        result = self._copy()
        result._filters += ((filter.field_path, filter.op_string, filter.value),)
        return result

    def where_any(self, filter: Or) -> StrictFirestoreIdQuery:
        """Flat equality-only disjunction; test_early_session_conflict_emulator.py proves the shape."""
        for leaf in filter.filters:
            if not isinstance(leaf, FieldFilter) or leaf.op_string != '==':
                raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
            if leaf.field_path == '__name__':
                # Production refuses a document-name branch without a composite index.
                raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        result = self._copy()
        result._any = filter
        return result

    def _matches_any(self, value: dict[str, Any]) -> bool:
        return self._any is None or any(
            leaf.field_path in value and value[leaf.field_path] == leaf.value for leaf in self._any.filters
        )

    def select(self, fields: tuple[str, ...]) -> StrictFirestoreIdQuery:
        if fields and not (
            (self._path[-1] == 'action_items' and fields == ('conversation_id',))
            or (self._any is not None and fields == ('status', 'engine'))
        ):
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        result = self._copy()
        result._projection = fields
        return result

    def limit(self, count: int) -> StrictFirestoreIdQuery:
        if type(count) is not int or count <= 0:
            raise ValueError('query limit must be a positive integer')
        result = self._copy()
        result._limit = count
        return result

    def stream(self, *, transaction: StrictFirestoreTransaction | None = None, retry=None, timeout=None):
        if (
            self._path[-1] == 'deleted_conversations'
            and self._projection == ()
            and self._limit == 1
            and transaction is None
        ):
            for path in self._database.rows:
                if path[:-1] == self._path:
                    snapshot = StrictFirestoreSnapshot({})
                    snapshot.reference = StrictFirestoreDocument(self._database, path)
                    return [snapshot]
            return []
        if retry is not None or timeout is not None:
            raise UnsupportedFirestoreOperationError('unexpected query options')
        # Task rewrites and the legacy recap lookup read whole documents in a transaction.
        recap_lookup = (
            self._path[-1] == 'daily_summaries'
            and self._limit == 5
            and len(self._filters) == 1
            and self._filters[0][:2] == ('date', '==')
            and self._any is None
        )
        whole = (
            transaction is not None
            and (self._path[-1] in ('action_items', 'action_item_deletions') or recap_lookup)
            and self._projection is None
        )
        if not (self._filters or self._any) or (self._projection is None and not whole) or self._limit is None:
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        if transaction is not None:
            if transaction._database is not self._database:
                raise ForeignTransactionError('Firestore transaction and query must belong to the same store')
            transaction._assert_read_allowed()
        elif self._projection != ('conversation_id',):
            raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')
        rows = []
        for path, value in sorted(self._database.rows.items()):
            if (
                path[:-1] == self._path
                and (self._after_id is None or path[-1] > self._after_id)
                and self._matches_any(value)
                and all(
                    field in value and (value[field] == expected if op == '==' else value[field] in expected)
                    for field, op, expected in self._filters
                )
            ):
                snapshot = StrictFirestoreSnapshot(
                    value if whole else {field: value[field] for field in self._projection if field in value}
                )
                snapshot.reference = StrictFirestoreDocument(self._database, path)
                if whole:
                    # Only "written again since its creation" is modelled, for transactional updates.
                    snapshot.create_time = datetime.now(timezone.utc)
                    snapshot.update_time = snapshot.create_time + timedelta(
                        microseconds=int(path in self._database.rewritten)
                    )
                rows.append(snapshot)
        return iter(rows[: self._limit])


class StrictFirestoreTransaction:
    def __init__(
        self, database: StrictFirestore, *, allow_reads_after_writes: bool = False, require_begun: bool = False
    ):
        self._database = database
        self._require_begun = require_begun
        self._allow_reads_after_writes = allow_reads_after_writes
        self.lock = database.lock
        self.creates: list[tuple[tuple[str, ...], dict[str, Any]]] = []
        self.sets: list[tuple[tuple[str, ...], dict[str, Any]]] = []
        self.updates: list[tuple[tuple[str, ...], dict[str, Any]]] = []
        self.deletes: list[tuple[str, ...]] = []
        self.has_written = False
        self._read_only = False
        self._max_attempts = 1
        self._id: bytes | None = None

    # The Firestore ``@transactional`` decorator drives these lifecycle hooks.
    # They deliberately keep this fixture single-attempt: it guards production
    # read-before-write ordering without pretending to model contention retries.
    def _clean_up(self) -> None:
        self._id = None

    def _begin(self, retry_id: bytes | None = None) -> None:
        self._id = retry_id or b'strict-firestore-transaction'

    def _commit(self) -> None:
        # Bridge publication is an update-only transaction. Its version must
        # identify this write, even if another upload runs before the claim.
        if self.updates and all(set(patch) == {'sync_bridge_audio_target'} for _, patch in self.updates):
            self.write_results = [
                SimpleNamespace(update_time=self._database.bridge_version(path)) for path, _ in self.updates
            ]

    def _rollback(self) -> None:
        return None

    def _assert_read_allowed(self) -> None:
        if self.has_written and not self._allow_reads_after_writes:
            raise ReadAfterWriteError('Firestore transactions must complete all reads before the first write')

    def _assert_reference_belongs(self, ref: StrictFirestoreDocument) -> None:
        # The SDK refuses an unbegun transaction; only @firestore.transactional begins one.
        if self._require_begun and self._id is None:
            raise ValueError('Transaction not in progress, cannot be used in API requests.')
        if ref._database is not self._database:
            raise ForeignTransactionError('Firestore transaction and document reference must belong to the same store')

    def set(self, ref: StrictFirestoreDocument, data: dict[str, Any], *, merge: bool = False) -> None:
        self._assert_reference_belongs(ref)
        _assert_storable(data)
        self.has_written = True
        payload = deepcopy(data)
        self.sets.append((ref.path, payload))
        if merge:
            if (ref.path[0] in ('app_review_config', 'legal_holds') and len(ref.path) == 2) or (
                len(ref.path) == 4
                and ref.path[0] == 'users'
                and ref.path[2]
                in (
                    'daily_summary_generation',
                    'memory_historical_overrides',
                    'summary_auto_retry',
                    'processing_backlog',
                    'stt_cap_live_storage',
                )
            ):
                # App-review persists a complete top-level config snapshot with
                # merge=True, preserving fields owned by other writers. A legal
                # hold merges flat top-level fields the same way (place keeps
                # release fields, release keeps placement fields). Historical
                # memory overrides preserve fields owned by other writers. The automatic
                # summary retry arm merges flat fields and keeps the sweep's attempt marker.
                # A new backlog choice sets flat fields and empty maps, and Firestore writes an empty map whole.
                # The held-audio month counter merges two flat numbers.
                prior = deepcopy(self._database.rows.get(ref.path) or {})
                prior.update(payload)
                self._database.rows[ref.path] = prior
            elif (
                len(ref.path) == 4
                and ref.path[0] == 'users'
                and ref.path[2] == 'deleted_conversations'
                and set(data) == {'unresolved_source_ids'}
                and isinstance(data['unresolved_source_ids'], ArrayUnion)
            ):
                row = self._database.rows.setdefault(ref.path, {})
                prior_ids = row.get('unresolved_source_ids', [])
                row['unresolved_source_ids'] = list(dict.fromkeys([*prior_ids, *data['unresolved_source_ids'].values]))
            elif ref.path[0] == 'batch_pipeline_privacy' and len(ref.path) == 2 and data == {'go_batch_custody': True}:
                # The Go enrollment marker merges one scalar into existing revocation state.
                self._database.rows.setdefault(ref.path, {}).update(payload)
            elif len(ref.path) == 2 and ref.path[0] in (
                'conversation_batch_purge_jobs',
                'conversation_erasure_jobs',
                'conversation_partial_erasure_jobs',
                'session_audio_purge_jobs',
            ):
                # A delete's obligation merges flat fields into any earlier arm.
                self._database.rows.setdefault(ref.path, {}).update(deepcopy(payload))
            elif ref.path[0] == 'users' and len(ref.path) == 2:
                # Firestore merge=True recursively merges nested maps while replacing
                # scalar/list leaves, matching emulator behavior for users/{uid} writes.
                def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
                    merged = deepcopy(base)
                    for key, value in patch.items():
                        if isinstance(value, dict) and isinstance(merged.get(key), dict):
                            merged[key] = _deep_merge(merged[key], value)
                        else:
                            merged[key] = deepcopy(value)
                    return merged

                self._database.rows[ref.path] = _deep_merge(self._database.rows.get(ref.path) or {}, payload)
            elif set(data) == {'generation'} and isinstance(data['generation'], Increment):
                # Proven by fsr_people_generation_emulator_test.py: set+Increment
                # without merge replaces the counter and repeatedly stores 1.
                prior = dict(self._database.rows.get(ref.path) or {})
                value = prior.get('generation', 0)
                prior['generation'] = (value if type(value) in (int, float) else 0) + data['generation'].value
                self._database.rows[ref.path] = prior
            else:
                raise UnsupportedFirestoreOperationError('unsupported merge set path for the strict Firestore fixture')
        else:
            self._database.rows[ref.path] = payload

    def create(self, ref: StrictFirestoreDocument, data: dict[str, Any]) -> None:
        self._assert_reference_belongs(ref)
        _assert_storable(data)
        self.has_written = True
        if ref.path in self._database.rows:
            raise RuntimeError('document already exists')
        payload = deepcopy(data)
        self.creates.append((ref.path, payload))
        self._database.rows[ref.path] = payload

    def update(self, ref: StrictFirestoreDocument, patch: dict[str, Any]) -> None:
        self._assert_reference_belongs(ref)
        _assert_storable(patch)
        self.has_written = True
        if ref.path not in self._database.rows:
            raise RuntimeError('missing row')
        payload = deepcopy(patch)
        # Model the nested checkout publication timestamp at write time,
        # never when the request prepared the receipt.
        if (patch.get('stripe_checkout_intent') or {}).get('published_at') is SERVER_TIMESTAMP:
            payload['stripe_checkout_intent']['published_at'] = datetime.now(timezone.utc)
        self.updates.append((ref.path, payload))
        self._database.rewritten.add(ref.path)
        # Emulator proof: test_conversation_terminal_family_firestore.py covers
        # nested updates, quoted keys, and replacement of non-map ancestors.
        for key, value in payload.items():
            if key == 'sync_merged_from' and isinstance(value, ArrayUnion):
                row = self._database.rows[ref.path]
                value = list(dict.fromkeys([*row.get(key, []), *value.values]))
            parts = FieldPath.from_api_repr(key).parts
            parent = self._database.rows[ref.path]
            for part in parts[:-1]:
                if not isinstance(parent.get(part), dict):
                    parent[part] = {}
                parent = parent[part]
            parent[parts[-1]] = value

    def delete(self, ref: StrictFirestoreDocument) -> None:
        self._assert_reference_belongs(ref)
        self.has_written = True
        self.deletes.append(ref.path)
        self._database.rows.pop(ref.path, None)

    def get(self, *args: Any, **kwargs: Any) -> None:
        raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')

    def get_all(self, *args: Any, **kwargs: Any) -> None:
        raise UnsupportedFirestoreOperationError(f'StrictFirestore supports only {_SUPPORTED_OPERATIONS}')


class StrictFirestore:
    """In-memory Firestore double with strict read-before-write transactions.

    ``allow_reads_after_writes`` is an explicit, greppable opt-out for tests
    that intentionally do not exercise Firestore transaction semantics. It
    defaults to ``False`` and must not be used by production-boundary tests.
    ``require_begun`` rejects an unbegun transaction as the SDK does, for tests
    that drive a full ``run`` path rather than an inner transaction body.
    """

    def __init__(
        self,
        rows: dict[tuple[str, ...], dict[str, Any]] | None = None,
        *,
        allow_reads_after_writes: bool = False,
        require_begun: bool = False,
    ):
        self.rows = deepcopy(rows or {})
        self.rewritten: set[tuple[str, ...]] = set()
        self._require_begun = require_begun
        self.lock = RLock()
        self._allow_reads_after_writes = allow_reads_after_writes
        self.transactions: list[StrictFirestoreTransaction] = []

    def bridge_version(self, key):
        updates = sum(path == key for tx in self.transactions for path, _ in tx.updates)
        return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=updates)

    def collection(self, name: str) -> StrictFirestoreCollection:
        return StrictFirestoreCollection(self, (name,))

    def document(self, path: str) -> StrictFirestoreDocument:
        segments = tuple(segment for segment in path.split('/') if segment)
        if len(segments) < 2 or len(segments) % 2 != 0:
            raise ValueError('Firestore document paths require an even number of non-empty segments')
        return StrictFirestoreDocument(self, segments)

    def transaction(self, max_attempts: int | None = None) -> StrictFirestoreTransaction:
        transaction = StrictFirestoreTransaction(
            self, allow_reads_after_writes=self._allow_reads_after_writes, require_begun=self._require_begun
        )
        if max_attempts is not None:
            transaction._max_attempts = max_attempts
        self.transactions.append(transaction)
        return transaction

    def get_all(
        self,
        references: list[StrictFirestoreDocument],
        *,
        field_paths: list[str] | None = None,
        timeout: float | None = None,
        retry: Any = None,
        transaction: StrictFirestoreTransaction | None = None,
    ) -> list[StrictFirestoreSnapshot]:
        if timeout is not None and field_paths == ['id', 'kept_by_merge', 'sync_merged_into']:
            assert 0 < timeout <= 3 and retry is FIRESTORE_NO_RETRY
        elif timeout is not None:
            assert 0 < timeout <= 3 and (retry is None or field_paths == ['id'])
        # Whole-document BatchGet (no field mask), the folder-membership mask and the v3 size quarantine's
        # pending-marker masks (a non-transactional read of one or two fields) are modelled,
        # and so is the existence check of conversation markers.
        if field_paths is not None and field_paths not in (
            *_VISIBILITY_MASKS,
            [*_VISIBILITY_MASKS[3], 'recording'],
            _RECORDING_DISCLOSURE,
            _GENERATION_DISCLOSURE,
            _MOBILE_LATE_FIELDS,
            _STT_DISPATCH_FIELDS,
            ['processing_tier'],
            _OUTLINE_EVIDENCE,
            ['deleted_spans', 'send_blocked_spans'],
            _MERGE_PART_FIELDS,
            ['folder_id'],
            ['v3_pending'],
            ['v3_pending', 'v3_pending_since'],
            ['id'],
            _CUT_FIELDS,
            *_EARLY_RECORDING_FIELDS,
        ):
            raise UnsupportedFirestoreOperationError('unsupported BatchGet field mask')
        snapshots = []
        for reference in reversed(references):
            if reference._database is not self:
                raise ForeignTransactionError('BatchGet and document reference must belong to the same store')
            snapshot = reference.get(transaction=transaction, field_paths=field_paths)
            snapshot.reference = reference
            snapshots.append(snapshot)
        return snapshots
