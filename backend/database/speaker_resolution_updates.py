"""Revision-fenced identity-only persistence after late capture audio arrives."""

import copy
import logging
from typing import Callable, Optional
from utils.observability.queue_flow_transaction import track_queue_transaction
from google.cloud import firestore
import config.speaker_match_scores as match_scores
from database import conversations, transcript_multipart, transcript_part_retirement, transcript_pointer
from database._client import get_data_plane_firestore_client as get_firestore_client
from database.account_deletion_marker import account_deletion_document
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.conversation_revisions import firestore_revision_datetime

logger = logging.getLogger(__name__)


def persist_speaker_resolution_if_current(
    uid: str,
    conversation_data: dict,
    *,
    expected_updated_at,
    on_committed_identity: Optional[Callable[[dict, dict], None]] = None,
    on_outcome: Optional[Callable[[str, str], None]] = None,
    memory_patch_builder: Optional[Callable[[dict, Callable[[], list], list], Optional[dict]]] = None,
    on_memory_armed: Optional[Callable[[], None]] = None,
) -> bool:
    """Identity-only commit: refuse every intervening write, including manual edits.

    No lifecycle, summary, task, or processing admission is owned by this path.
    Protection is copied from the read snapshot and a migration defeats its CAS.
    When ``memory_patch_builder`` returns an update dict, it is applied in the
    same CAS transaction as the resolved segments and ``on_memory_armed`` runs
    only after the commit succeeds.
    """

    def observe(stage, reason):
        if on_outcome is not None:
            try:
                on_outcome(stage, reason)
            except Exception:
                logger.warning('owner_identity_retry_cas_record_failed')

    if expected_updated_at is None:
        observe('cas_refused', 'revision_changed')
        return False
    client = get_firestore_client()
    ref = (
        client.collection('users')
        .document(uid)
        .collection(conversations.conversations_collection)
        .document(conversation_data['id'])
    )
    armed_memory = [False]

    @track_queue_transaction(firestore.transactional)
    def persist(transaction):
        armed_memory[0] = False
        snapshot = ref.get(transaction=transaction)
        deleting = account_deletion_document(uid, firestore_client=client).get(transaction=transaction)
        current = snapshot.to_dict() or {}
        # Reasons follow the former OR's exact short-circuit order. Return the
        # verdict through the outer transaction; aborted/retried callbacks emit nothing.
        if not snapshot.exists:
            return False, 'missing', None
        if account_deletion_marker_blocks_access(
            marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
        ):
            return False, 'account_deleting', None
        if conversations.is_soft_deleted(current):
            return False, 'deleted', None
        if current.get('discarded'):
            return False, 'discarded', None
        if current.get('is_locked'):
            return False, 'locked', None
        if current.get('status') != 'completed':
            return False, 'not_completed', None
        if firestore_revision_datetime(getattr(snapshot, 'update_time', None)) != expected_updated_at:
            return False, 'revision_changed', None
        fields = ('transcript_segments', 'transcript_segments_compressed', 'speaker_resolution', match_scores.FIELD)
        patch = {key: copy.deepcopy(conversation_data[key]) for key in fields if key in conversation_data}
        receipt = conversations.decode_manual_speaker_assignments(
            uid, current.get('manual_speaker_assignments'), bool(current.get('manual_speaker_assignments_compressed'))
        )
        patch['transcript_segments'] = conversations.apply_manual_assignments(patch['transcript_segments'], receipt)
        prepared = conversations.encode_conversation_for_write(
            uid,
            dict(patch, id=conversation_data['id']),
            current.get('data_protection_level') or 'standard',
            conversation_state=current,
            allow_offload=not transcript_multipart.is_multipart(current.get('transcript_segments')),
        )
        decoded_before = None

        def before_segments():
            nonlocal decoded_before
            if decoded_before is None:
                decoded_before = conversations.decode_transcript_segments_verified(
                    uid, current.get('transcript_segments', []), bool(current.get('transcript_segments_compressed'))
                )
            return decoded_before

        identities = None
        if on_committed_identity is not None:
            # Decode the actual transaction snapshots, including protection and
            # the current manual receipt. Never observe the speculative payload.
            def readable(data):
                return {
                    'id': conversation_data['id'],
                    'transcript_segments': copy.deepcopy(
                        conversations.decode_transcript_segments_verified(
                            uid, data.get('transcript_segments', []), bool(data.get('transcript_segments_compressed'))
                        )
                    ),
                }

            identities = (
                {'id': conversation_data['id'], 'transcript_segments': copy.deepcopy(before_segments())},
                readable(prepared),
            )
        payload = {key: prepared[key] for key in fields if key in prepared}
        if memory_patch_builder is not None:
            memory_updates = memory_patch_builder(current, before_segments, patch['transcript_segments'])
            if memory_updates:
                payload.update(memory_updates)
                armed_memory[0] = True
        try:
            replacement = transcript_part_retirement.plan_replacement(
                transaction,
                ref,
                uid,
                current,
                patch['transcript_segments'],
                payload,
                firestore_client=client,
                deletion=deleting,
            )
        except transcript_multipart.InvalidMultipartTranscript:
            armed_memory[0] = False
            return False, 'multipart_unavailable', None
        if replacement is not None:
            replacement.stage(transaction, ref)
        transaction.update(ref, payload)
        return True, 'done', identities

    written, reason, identities = transcript_pointer.run_preloaded_transactional(client, persist)
    observe('cas_committed' if written else 'cas_refused', reason)
    if written:
        from database.owner_identity_availability import observe_safely

        observe_safely(uid, conversation_data['id'])
        if armed_memory[0] and on_memory_armed is not None:
            try:
                on_memory_armed()
            except Exception as error:
                logger.warning(
                    'event=speaker_resolution_memory_wake outcome=failed exception_type=%s', type(error).__name__
                )
        if on_committed_identity is not None:
            try:
                on_committed_identity(*identities)
            except Exception as error:
                # Observability cannot turn an authoritative commit into failure.
                logger.warning(
                    'event=owner_identity_repair_metrics outcome=failed exception_type=%s', type(error).__name__
                )
        conversations.invalidate_people_stats_cache(uid)
        # Typesense explicitly excludes transcript/identity fields. This update
        # changes none of its allow-listed projection inputs.
    return bool(written)
