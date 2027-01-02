"""
Conversation Merge Utilities (Simplified)

This module provides functions for merging multiple conversations into one.
1. Creates a NEW conversation with merged raw data
2. Calls process_conversation() to generate all derived data
3. Deletes ALL source conversations

"""

from utils.conversations.index_delete_reason import delete_for
from utils.conversations.layer import read_product as read_product_conversation
import config.speaker_match_scores as match_scores
from config import historical_tier
from config.batch_pipeline import PLACEMENT_RUN_FIELD
from config.conversations_v3 import released_audio_purge_paused
from config.record_wal_storage import canonical_regional_bucket
import copy
import functools
import json
import random
import time
import uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from google.api_core import exceptions as google_exceptions

import database.conversations as conversations_db
from database.record_audio import fence_record_audio_removal
from database import conversation_tombstones, conversations_v3_backfill_runs, merged_sources, redis_db
from database.conversation_merge_policy import TARGET_JOB, UploadPending, source_has_merge_receipt, unsafe_speech
from database._client import db as firestore_db
from database.go_conversation_purge import GO_SESSION_BINDING, merged_cloud_sync
from database.kept_originals import merged_by_hand as _merged_by_hand, record_destination
from database.vector_db import delete_action_item_vectors_batch, delete_vector
from models.audio_file import AudioFile
from models.conversation import Conversation
from models.conversation_enums import ConversationStatus
from models.finalization_owner import FinalizationOwnedElsewhere, python_owns_finalization
from models.structured import Structured
from utils.memory.memory_service import MemoryService
from utils.metrics import OMI_SYNC_BRIDGE_AUDIO_COPY_TOTAL
from utils.memory.retraction_scope import (
    canonical_intake_is_fenced,
    historical_source_conversation_ids,
    retraction_can_be_skipped,
)
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator, OMI_SPEAKER_ID_SENTINEL
from utils.conversations.datetime_utils import coerce_utc_datetime
from utils.conversations.merge_skipped_audio import (
    SkippedAudioNotCovered,
    require_skipped_audio_covered,
    stored_chunk_pcm,
)
from utils.conversations.projection_payload import omit_null_processing_state
from utils.conversations import lifecycle as lifecycle_service, merge_steps, media_disclosure, merge_speech
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.smart_merge_audit import record_survivor_deleted
from utils.speech_profile_deletion import delete_voice_samples_taught_from
from utils.cloud_tasks import is_audio_merge_dispatch_enabled, is_conversation_batch_purge_dispatch_configured
from utils.other.audio_framed_projection import upload_projection
from utils.other.audio_outbox import AudioReceipt, copy_framed_capture
from utils.other import storage as audio_storage
from utils.other.storage import (
    compute_audio_files_fingerprint,
    delete_conversation_audio_files,
    enqueue_conversation_artifact_build,
    list_audio_chunks,
    _get_storage_client,
    private_cloud_sync_bucket,
)

try:
    from utils.other.storage import owner_storage_write_gate
except ImportError:
    # Narrow test-double compatibility for import-isolated merge tests whose
    # storage module predates the owner-write fence.
    def owner_storage_write_gate(uid: Any, bucket: Any = None) -> Any:
        return nullcontext()


import logging

logger = logging.getLogger(__name__)


class MergeFailurePhase(str, Enum):
    """Where perform_merge_async had progressed when failure handling runs."""

    BEFORE_SOURCE_DELETION = "before_source_deletion"
    SOURCE_DELETION_STARTED = "source_deletion_started"


def _coerce_dt(value):
    return coerce_utc_datetime(value)


_UTC_MIN = datetime.min.replace(tzinfo=timezone.utc)


def _photo_created_at_sort_key(photo: Dict) -> datetime:
    created_at = coerce_utc_datetime(photo.get("created_at"))
    if created_at is None:
        logger.warning(
            "conversation_merge_photo_missing_or_invalid_created_at",
            extra={
                "photo_id": photo.get("id"),
                "has_created_at": "created_at" in photo,
            },
        )
        return _UTC_MIN
    return created_at


# Timestamp fields touched by the merge pipeline. Coerced once at the entry
# point so every downstream caller (sort key, max(), .isoformat(), gap math
# in _merge_transcript_segments) can assume a uniform tz-aware datetime
# rather than re-checking the source type at each use site.
_TIMESTAMP_FIELDS = ("started_at", "finished_at", "created_at")
_MAX_JOINED_IDS = 500  # keeps a much-merged row small


def _normalize_conversation_timestamps(conversations: List[Dict]) -> List[Dict]:
    """Return shallow-copied conversation dicts with timestamp fields coerced.

    Older conversation docs persisted ``started_at`` / ``finished_at`` /
    ``created_at`` as ISO strings while newer docs store them as Firestore
    ``Timestamp`` (deserialised to tz-aware ``datetime``). Mixed shapes break
    ``sorted()`` key comparisons, ``max()``, datetime subtraction in
    ``_merge_transcript_segments``, and ``.isoformat()`` calls in
    ``perform_merge_async`` — each of which would otherwise raise and trip
    the outer ``except`` in ``perform_merge_async``, silently failing the
    merge for the same user population fixed by ``_coerce_dt`` in the
    validation step.

    We shallow-copy each dict so the source row in the caller's list isn't
    mutated. Unparseable timestamps degrade to ``None``; downstream sites
    already guard against ``None`` (e.g. ``if prev_finished and curr_started``)
    so a single bad field does not abort the merge.
    """
    normalized = []
    for conv in conversations:
        c = dict(conv)
        for field in _TIMESTAMP_FIELDS:
            if field in c:
                c[field] = _coerce_dt(c[field])
        normalized.append(c)
    return normalized


def validate_merge_compatibility(
    conversations: List[Dict],
) -> Tuple[bool, Optional[str], Optional[str]]:
    """
    Validate if conversations can be merged.

    Args:
        conversations: List of conversation dictionaries

    Returns:
        Tuple of (is_valid, error_message, warning_message)

    Rejection criteria (hard failures):
    - Less than 2 conversations
    - Duplicate conversations
    - Any conversation is a soft-deleted tombstone
    - Any conversation is locked
    - Any conversation is not completed (processing/merging/in_progress)

    Warning criteria (soft, user informed but not blocked):
    - Large time gaps between conversations (> 1 hour)
    """
    if len(conversations) < 2:
        return False, "At least 2 conversations required to merge", None

    conv_ids = [conv.get("id") for conv in conversations if conv.get("id")]
    if len(conv_ids) != len(set(conv_ids)):
        return False, "Cannot merge duplicate conversations.", None
    if len(set(conv_ids)) < 2:
        return False, "At least 2 distinct conversations required to merge.", None

    # Check none are soft-deleted. A soft-deleted tombstone is invisible to the
    # user, so merging it resurrects deleted content into a new visible
    # conversation — the inverse of the tombstone contract the sync merge path
    # already enforces (see conversations_db.eligible_merge_target, #10119).
    # `get_conversation` returns tombstones unfiltered and the /merge endpoint
    # only 404s on a missing (None) doc, so a deleted id passed by an API client
    # or a delete-vs-merge race would otherwise flow straight through.
    for conv in conversations:
        if conv.get("deleted"):
            return False, "Cannot merge a deleted conversation.", None

    if len(conversations) > 100 or len(conv_ids) != len(conversations) or any(unsafe_speech(c) for c in conversations):
        return False, "Conversation unavailable for merge.", None

    if any(source_has_merge_receipt(conv) for conv in conversations):
        return False, "A conversation is already incorporated into a merged result.", None

    # Check none are locked
    for conv in conversations:
        if conv.get("is_locked", False):
            return (
                False,
                "Cannot merge locked conversations. Please unlock them first.",
                None,
            )

    # Check all are completed
    for conv in conversations:
        status = conv.get("status", "completed")
        if status != "completed":
            return (
                False,
                f"Conversation {conv['id']} is not ready (status: {status}). Wait for it to complete.",
                None,
            )

    # Generate warnings for large gaps (but don't reject)
    warnings = []
    _UTC_MIN = datetime.min.replace(tzinfo=timezone.utc)
    sorted_convs = sorted(conversations, key=lambda c: _coerce_dt(c.get("started_at")) or _UTC_MIN)

    for i in range(1, len(sorted_convs)):
        prev_finished = _coerce_dt(sorted_convs[i - 1].get("finished_at"))
        curr_started = _coerce_dt(sorted_convs[i].get("started_at"))
        if prev_finished and curr_started:
            gap_hours = (curr_started - prev_finished).total_seconds() / 3600
            if gap_hours > 1:
                warnings.append(f"{gap_hours:.1f}h gap detected")

    warning_msg = "; ".join(warnings) if warnings else None
    return True, None, warning_msg


def _earlier_sources(conversations: List[Dict]) -> List[str]:
    """What the sources were themselves merged from. Their rows go, and a later deletion must still find the result."""
    merges = [(conv.get('external_data') or {}).get('merge_metadata') or {} for conv in conversations]
    keys = ('source_conversation_ids', 'earlier_source_ids')
    return sorted({cid for merge in merges for key in keys for cid in merge.get(key) or []})


def _joined_sources(conversations: List[Dict]) -> List[str]:
    """What automatic merges had joined into the sources. A voice sample can name such a conversation too."""
    ids: Dict[str, None] = {}
    for conv in conversations:
        merge = (conv.get('external_data') or {}).get('merge_metadata') or {}
        ids.update(dict.fromkeys([*(conv.get('sync_merged_from') or []), *(merge.get('joined_source_ids') or [])]))
    return list(ids)[:_MAX_JOINED_IDS]


def _checked_inputs(uid: str, ids: List[str], *, pending_job=None, target_id=None) -> List[Dict]:
    if not 2 <= len(ids) <= 100 or len(set(ids)) != len(ids):
        raise ValueError('Invalid merge inputs')
    rows = []
    for cid in ids:
        row = read_product_conversation(conversations_db.get_conversation, uid, cid)
        if not row or row.get('id') != cid or row.get('owner_uid', uid) != uid:
            raise ValueError('Merge source unavailable')
        if pending_job and row.get('merge_job_id') != pending_job:
            raise ValueError('Merge source no longer reserved')
        if source_has_merge_receipt(row) and row.get('transcript_corrections_moved_to') != target_id:
            raise ValueError('Merge source unavailable')
        if not python_owns_finalization(row):
            raise FinalizationOwnedElsewhere()
        if not media_disclosure.mergeable(uid, row) or conversation_tombstones.is_deleted(uid, cid, live_only=True):
            raise ValueError('Merge source unavailable')
        rows.append(row)
    return rows


def perform_merge_async(
    uid: str,
    conversation_ids: List[str],
    reprocess: bool = True,
    *,
    merge_job_id: str | None = None,
    merge_lease_epoch: int = 0,
    merge_target_id: str | None = None,
    enforce_audio: bool = False,
    empty_donors: Optional[Set[str]] = None,
) -> bool | None:
    """
    Background task to perform conversation merge.

    Simplified flow:
    1. Fetch all source conversations
    2. Merge raw data (transcripts, photos)
    3. Copy audio chunks with adjusted timestamps
    4. Create NEW conversation with merged raw data
    5. Process conversation (generates title, summary, action items, memories, etc.)
    6. Delete ALL source conversations
    7. Send FCM notification

    Args:
        uid: User ID
        conversation_ids: List of conversation IDs to merge
        reprocess: Whether to process merged conversation (generate summary, etc.)
    """
    from utils.conversations.process_conversation import process_conversation
    from utils.notification_dispatch import dispatch_merge_completed

    def checkpoint(phase: str | None = None) -> None:
        if merge_job_id is not None:
            lifecycle_service.merge_jobs.checkpoint(merge_job_id, merge_lease_epoch, phase)

    step = functools.partial(merge_steps.run_step, uid, checkpoint if merge_job_id else None)
    new_conversation_id: Optional[str] = None
    failure_phase = MergeFailurePhase.BEFORE_SOURCE_DELETION
    checking_inputs = True
    making_summary = False
    try:
        checkpoint()
        conversations = _checked_inputs(uid, conversation_ids)
        originals = {row['id']: row for row in conversations}
        v3_merge = any(
            c.get('v3_derived') or c.get('v3_recording_ids') or c.get('recording_pieces') for c in conversations
        )

        # Normalise timestamp fields once so the sort key, max() reducer,
        # .isoformat() metadata, and _merge_transcript_segments arithmetic
        # below can all assume tz-aware datetimes regardless of how each
        # source doc persisted its timestamps. See _coerce_dt for shape
        # details and rationale.
        conversations = _normalize_conversation_timestamps(conversations)

        # Sort by started_at (earliest first). _UTC_MIN keeps sort total even
        # if a doc has no (or an unparseable) started_at.
        _UTC_MIN = datetime.min.replace(tzinfo=timezone.utc)
        sorted_convs = sorted(conversations, key=lambda c: c.get("started_at") or _UTC_MIN)

        # 2. Merge raw data
        merged_segments, segment_placements = _merge_transcript_segments_with_placements(sorted_convs)
        # Validate the metadata that will actually be persisted before the first copy.
        merge_metadata = {
            "merged_at": datetime.now(timezone.utc).isoformat(),
            "source_conversation_ids": conversation_ids,
            "earlier_source_ids": _earlier_sources(sorted_convs),
            "joined_source_ids": _joined_sources(sorted_convs),
            "source_details": [
                {
                    "id": c["id"],
                    "started_at": c.get("started_at").isoformat() if c.get("started_at") else None,
                    "finished_at": c.get("finished_at").isoformat() if c.get("finished_at") else None,
                    "source": c.get("source", "unknown"),
                }
                for c in sorted_convs
            ],
        }

        details = {}
        if merge_job_id:
            # Validate on copies so a failed ordinary-only attempt keeps the original offsets and metadata.
            try:
                details = {cid: merge_speech.detail(row) for cid, row in originals.items()}
                placed = merged_segments.copy()
                merge_speech.verify_placements(sorted_convs, placed, segment_placements, details)
                candidate = dict(merge_metadata, source_details=[details[c['id']] for c in sorted_convs])
                merge_speech.leaves(
                    dict(
                        id=merge_target_id,
                        started_at=sorted_convs[0]['started_at'],
                        finished_at=_resolve_merged_finished_at(sorted_convs),
                        external_data={'merge_metadata': candidate},
                        v3_recording_ids=any(c.get('v3_recording_ids') for c in conversations),
                        **{TARGET_JOB: merge_job_id},
                    )
                )
            except (ValueError, OverflowError):
                if v3_merge:
                    raise
                details = {}
            else:
                merge_metadata, merged_segments = candidate, placed
        checking_inputs = False
        merged_photos = _collect_all_photos(uid, sorted_convs)

        # 3. Generate new conversation ID and copy audio chunks
        checkpoint('target_started')
        new_conversation_id = merge_target_id or str(uuid.uuid4())
        # skip_existing: merge retries and re-processing campaigns re-copy
        # every chunk unconditionally otherwise, creating a superseded
        # generation per object per run (the 10-16..19 CloneObject burst).
        # The bridge copy skips a destination already holding the same bytes
        # and preconditions concurrent writers on the destination generation.
        # strict: step 9 deletes every source's audio, so a failure to build the
        # merged AudioFile records must abort here rather than save audio_files=[].
        # Check every source before the first listing, including a v3 source's own audio.
        packs_before_copy = {
            c['id']: lifecycle_service.merge_jobs.regional_pack_paths(uid, c['id'], before_copy=True)
            for c in sorted_convs
            if enforce_audio
        }
        # Step 9 erases every source's own folder, even if it holds audio without a file record.
        merged_audio_files = step(
            _copy_audio_chunks_for_merge,
            uid,
            sorted_convs,
            new_conversation_id,
            strict=True,
            skip_existing=True,
            deletion_attempt=merge_lease_epoch,
        )
        # Pieces of a source's own audio are rebuilt below from the copied files.
        v3_pieces = [p for c in sorted_convs for p in c.get('recording_pieces') or [] if p['recording_id'] != c['id']]
        v3_files = []
        if v3_merge:
            v3_files = [
                af
                for c in sorted_convs
                if c.get('v3_derived')
                for af in c.get('audio_files') or []
                if not _owns_audio_file(c, af)
            ]

            v3_pieces.extend(
                {'recording_id': new_conversation_id, 'audio_file_id': af.id, 'start': 0.0, 'end': af.duration}
                for af in merged_audio_files
            )

        # 4. Determine basic fields from source conversations
        # Use earliest conversation's dates. created_at fallback uses
        # `or` (not `.get(..., default)`) so a present-but-None field still
        # falls back to "now" — the normaliser turns unparseable strings
        # into None.
        created_at = sorted_convs[0].get("created_at") or datetime.now(timezone.utc)
        started_at = sorted_convs[0].get("started_at")
        finished_at = _resolve_merged_finished_at(sorted_convs)
        language = sorted_convs[0].get("language", "en")
        source = sorted_convs[0].get("source", "omi")

        # Visibility: most restrictive wins
        visibility = _determine_visibility(sorted_convs)

        # Private cloud sync: True if any has it, or a Go upload without the flag and none says off
        private_cloud_sync_enabled = merged_cloud_sync(sorted_convs)

        # Custom STT: True if any source was transcribed on a third-party
        # provider, so the merged conversation keeps accurate provenance (#7690).
        # A custom-STT source must not be able to shed the marker by merging with
        # a normal-STT one.
        uses_custom_stt = any(c.get('uses_custom_stt', False) for c in sorted_convs)

        # Historical tier (T1+): a merge of old backfill stays summary-only, so the
        # owner's merge cannot buy derived effects the tier withholds.
        historical = any(historical_tier.is_historical(c) for c in sorted_convs)
        placement_run = next((c.get(PLACEMENT_RUN_FIELD) for c in sorted_convs if c.get(PLACEMENT_RUN_FIELD)), None)

        # Discarded: only if ALL are discarded
        discarded = all(c.get("discarded", False) for c in sorted_convs)

        # Geolocation: use first conversation's
        geolocation = sorted_convs[0].get("geolocation")

        # Capture provenance is safe to retain only when every source came
        # from the same known device.
        client_device_id, client_platform = _shared_client_device_provenance(sorted_convs)

        # 6. Create new conversation object
        new_conversation = Conversation(
            id=new_conversation_id,
            created_at=created_at,
            started_at=started_at,
            finished_at=finished_at,
            structured=Structured(),  # Empty - will be generated by process_conversation
            language=language,
            source=source,
            transcript_segments=merged_segments,
            speaker_match_scores=match_scores.aggregate(sorted_convs),
            photos=merged_photos,
            audio_files=[*merged_audio_files, *v3_files],
            geolocation=geolocation,
            visibility=visibility,
            private_cloud_sync_enabled=private_cloud_sync_enabled,
            uses_custom_stt=uses_custom_stt,
            discarded=discarded,
            status=ConversationStatus.processing,
            client_device_id=client_device_id,
            client_platform=client_platform,
            external_data={"merge_metadata": merge_metadata},
            **({'processing_tier': historical_tier.TIER} if historical else {}),
            **(
                {
                    'v3_derived': True,
                    'manual_end': any(c.get('manual_end') for c in sorted_convs),
                    'recording_pieces': v3_pieces,
                    'v3_recording_ids': list(
                        dict.fromkeys(rid for c in sorted_convs for rid in c.get('v3_recording_ids') or [])
                    ),
                    'kind': 'conversation',
                    'tile_state': 'writing' if reprocess or any(c.get('manual_end') for c in sorted_convs) else 'done',
                    'home_hidden': False,
                }
                if v3_merge
                else {}
            ),
        )

        # 7. Save stub conversation to database. The modeled field's None
        # default is omitted, never stamped: persist is merge=True, so a
        # dumped None would become an explicit Firestore key.
        checkpoint()
        merged_stub = omit_null_processing_state(new_conversation.model_dump())
        if v3_files:
            # The presentation model omits unreadable aliases and expands packed ones. Keep their storage bytes.
            merged_stub['audio_files'] = [af.model_dump() for af in merged_audio_files] + v3_files
        if placement_run:
            merged_stub[PLACEMENT_RUN_FIELD] = placement_run
        if merge_job_id is not None:
            merged_stub[TARGET_JOB] = merge_job_id
        # No input revision certifies the newly assembled transcript or its batch scopes.
        if any(
            c.get('sync_live_target') is False
            or c.get('sync_content_revision')
            or c.get('has_sync_speech')
            or media_disclosure.copies.has_sync(c)
            for c in sorted_convs
        ):
            merged_stub['sync_live_target'] = False
        step(lifecycle_service.create_processing_conversation, uid, merged_stub)

        # Build the conversation-level playback artifact for the merged conversation.
        # Fingerprint-named task: dedups with the enqueue process_conversation may
        # also fire on the reprocess path.
        if merged_audio_files and not v3_merge and is_audio_merge_dispatch_enabled():
            files_payload = [af.model_dump() for af in merged_audio_files]
            enqueue_conversation_artifact_build(
                uid,
                new_conversation_id,
                compute_audio_files_fingerprint(files_payload),
                caller="merge_conversations",
            )

        # Store photos in subcollection if any
        if merged_photos:
            step(conversations_db.store_conversation_photos, uid, new_conversation_id, new_conversation.photos)

        # 8. Process conversation to generate title, summary, action items, memories, etc.
        # Its tasks, goal progress and created webhook are held until a failure can no longer roll the record back.
        def unchanged_inputs(pending_job=None):
            fresh = _checked_inputs(
                uid, conversation_ids, pending_job=pending_job, target_id=new_conversation_id if pending_job else None
            )
            for row in fresh:
                original = originals[row['id']]
                if any(
                    row.get(key) != original.get(key)
                    for key in (
                        'started_at',
                        'finished_at',
                        'v3_recording_ids',
                        'v3_derived',
                        'transcript_segments',
                        'sync_content_revision',
                        'sync_live_target',
                        'has_sync_speech',
                    )
                ) or merge_speech.metadata(row) != merge_speech.metadata(original):
                    raise ValueError('Merge source changed')
            return fresh

        pending, sealed = True, False

        def verify_pending(owner, cid):
            # Until transfer the target can only be read through this job's still-live direct sources.
            if not pending:
                return False
            if owner != uid or cid != new_conversation_id:
                raise ValueError('Unexpected merge target')
            if sealed:
                # Held tasks run alongside claim transfer and source deletion. The seal verified
                # the inputs, and only the target is stable throughout cleanup.
                if conversation_tombstones.is_deleted(uid, cid, live_only=True):
                    raise ValueError('Merge target removed')
                target = read_product_conversation(conversations_db.get_conversation, uid, cid)
                media_disclosure.verify_merge_target(uid, target, merged_stub)
                return True
            checkpoint()
            fresh = unchanged_inputs(merge_job_id)
            target = read_product_conversation(conversations_db.get_conversation, uid, cid)
            if conversation_tombstones.is_deleted(uid, cid, live_only=True):
                raise ValueError('Merge target removed')
            media_disclosure.projected_merge_claims(uid, target, merged_stub, fresh)
            return True

        held_effects: List[Callable[[], None]] = []
        if reprocess or new_conversation.manual_end:
            # A failure here raises: the rollback removes this record and gives the sources back.
            making_summary = True

            def summarize() -> Conversation:
                # Processing mutates its input and registers callbacks. Publish only the successful attempt's effects.
                held_effects.clear()
                attempt = new_conversation.model_copy(deep=True) if merge_job_id else new_conversation
                if merge_job_id:
                    attempt._pending_merge_check = verify_pending
                    if attempt._speech_evidence is not None:
                        attempt._speech_evidence[TARGET_JOB] = merge_job_id
                with lifecycle_service.processing_admission_guard(
                    uid, new_conversation_id, rollback_on_failure=False, log_errors=merge_job_id is None
                ):
                    process_conversation(
                        uid,
                        attempt.language or "en",
                        attempt,
                        trigger=ProcessingTrigger.MERGE,
                        when_permanent=held_effects.append,
                    )
                return attempt

            new_conversation = step(summarize)
            making_summary = False
        else:
            # If not reprocessing, just mark as completed
            step(lifecycle_service.complete, uid, new_conversation_id)

        from database.review_overlay_merge import transfer

        if any(
            lifecycle_service.merge_jobs.regional_pack_paths(uid, cid, before_copy=False) != paths
            for cid, paths in packs_before_copy.items()
        ):
            raise RuntimeError('source audio arrived after the merge copied it')
        checking_inputs = True
        fresh = unchanged_inputs()
        seal = {}
        if details and v3_merge:
            target = conversations_db.get_conversation(uid, new_conversation_id)
            seal['expected_claims'] = media_disclosure.projected_merge_claims(uid, target, merged_stub, fresh)
        checkpoint('source_retraction')
        if empty_donors:
            if not audio_storage.bridge_audio_absent(uid, empty_donors):
                raise RuntimeError('Bridge donor audio appeared during merge')
            seal['checked_empty'] = empty_donors
        if step(
            transfer,
            uid,
            [c['id'] for c in sorted_convs],
            new_conversation_id,
            placements=segment_placements,
            **seal,
            firestore_client=firestore_db,
            **({'merge_job_id': merge_job_id, 'merge_lease_epoch': merge_lease_epoch} if merge_job_id else {}),
        ):
            # Undo receipts now name the merged record. Recovery must retain it.
            failure_phase = MergeFailurePhase.SOURCE_DELETION_STARTED

        checking_inputs = False
        sealed = True
        # Before the held effects write its tasks, so that they repeat none of the owner's. Twice: a source can hold
        # a task equal to one that only a later source brings.
        for conv in sorted_convs * 2:
            try:
                _keep_touched_tasks(uid, conv['id'], new_conversation_id)
            except Exception as e:  # Removing the source below does it again, and stops if it can't.
                logger.error(f"Error keeping touched tasks of {conv['id']}: {e}")

        if v3_merge:
            from database.conversations_v3 import transfer_claims

            # Publish the transaction's additions before any worker compares the sealed target.
            added = transfer_claims(uid, sorted_convs, merged_stub)
            if added:
                merged_stub['v3_recording_ids'] = [*merged_stub['v3_recording_ids'], *added]
                if new_conversation._speech_evidence is not None:
                    new_conversation._speech_evidence['v3_recording_ids'] = merged_stub['v3_recording_ids']

        # transfer() returns only once committed, so failure handling now keeps the merged
        # record; had it raised, the rollback would have deleted it. Announce it only now.
        for start_effect in held_effects:
            try:
                start_effect()
            except Exception as e:
                logger.error(f"Error starting a held effect for merged conversation {new_conversation_id}: {e}")

        if visibility in ('shared', 'public'):
            for register in (
                lambda: redis_db.store_conversation_to_uid(new_conversation_id, uid),
                lambda: redis_db.add_public_conversation(new_conversation_id),
            ):
                try:
                    register()
                except Exception as error:
                    logger.warning('Merged conversation share registration failed (%s)', type(error).__name__)

        # 9. Delete ALL source conversations and their related data.
        # One history pass for the whole merge: the per-source scan would
        # otherwise repeat it for every source, and the heavy cohort reaches
        # ~6.3k live rows. Only needed while the fence is closed, which is the
        # only state where the scan runs at all.
        historical_source_ids = (
            historical_source_conversation_ids(uid, memory_service=MemoryService(db_client=firestore_db))
            if canonical_intake_is_fenced()
            else None
        )
        for conv in sorted_convs:

            def mark_source_deletion_started() -> None:
                nonlocal failure_phase
                failure_phase = MergeFailurePhase.SOURCE_DELETION_STARTED

            checkpoint()
            claim = None
            if merge_job_id:
                claim = lifecycle_service.merge_jobs.store.CleanupClaim(
                    merge_job_id, merge_lease_epoch, new_conversation_id
                )
            _delete_conversation_and_related_data(
                uid,
                conv["id"],
                on_authoritative_retraction=mark_source_deletion_started,
                historical_source_ids=historical_source_ids,
                merged_into=new_conversation_id,
                **({('merge_claim' if enforce_audio else 'cleanup'): claim} if claim else {}),
            )

        pending = False

        # 10. Send FCM notification
        dispatch_merge_completed(uid, new_conversation_id, conversation_ids)

        logger.info(
            f"Merge completed: uid={uid}, new_id={new_conversation_id}, merged={len(conversation_ids)} conversations"
        )

        return True if merge_job_id else None

    except FinalizationOwnedElsewhere:
        logger.info('event=conversation_merge outcome=deferred reason=finalization_owned_elsewhere')
        if merge_job_id is not None:
            return False  # Durable recovery owns release of the source claims.
        _handle_merge_failure(uid, conversation_ids)
        return None
    except Exception as e:
        if merge_job_id is not None:
            if isinstance(e, UploadPending):
                raise
            # Recovery alone owns rollback of durable claims. A stale worker
            # must never complete sources belonging to a newer lease/job.
            merge_steps.report(e, 'recovery_pending')
            if checking_inputs or making_summary or isinstance(e, SkippedAudioNotCovered):
                _release_stopped_merge(merge_job_id, merge_lease_epoch)
            return False
        logger.error(f"Merge failed with exception: {e}")
        import traceback

        traceback.print_exc()
        _handle_merge_failure(
            uid,
            conversation_ids,
            merged_conversation_id=new_conversation_id,
            failure_phase=failure_phase,
        )
    finally:
        # Recovery may take over after a partial cleanup. No deferred task keeps this job's authority.
        pending = False


def _release_stopped_merge(job_id: str, epoch: int) -> None:
    """Hand the sources back now: waiting out the lease can't change a failed summary or skipped audio."""
    try:
        lifecycle_service.merge_jobs.reconcile(job_id, owner_epoch=epoch)
    except Exception as e:
        # The sweeper still recovers the job when its lease expires.
        logger.warning('event=conversation_merge outcome=release_failed exception_type=%s', type(e).__name__)


def _merge_transcript_segments(conversations: List[Dict]) -> List[Dict]:
    """The merged transcript of ``_merge_transcript_segments_with_placements``, without the placements."""
    return _merge_transcript_segments_with_placements(conversations)[0]


def _merge_transcript_segments_with_placements(conversations: List[Dict]) -> Tuple[List[Dict], List[List[int]]]:
    """
    Merge transcript segments from all conversations sequentially.

    Strategy:
    - Sort conversations by started_at
    - Append segments sequentially
    - Adjust timestamps to account for gaps between conversations
    - Sort the merged segments by start, so overlapping sources interleave

    Args:
        conversations: List of conversation dictionaries (already sorted by started_at)

    Returns:
        The merged transcript segment dictionaries, and the placements:
        ``placements[k][i]`` is the merged index of segment ``i`` of ``conversations[k]``.
        The correction transfer needs them because an interleaved source is not one block.
    """
    merged = []
    cumulative_offset = 0.0
    allocator = ConversationSpeakerIdAllocator()

    def source_has_manual_tags(source) -> bool:
        # A conversation carrying a manual speaker assignment (or a manual /
        # carried label) keeps its numeric speaker_ids — never move a manual
        # voice's authority while its receipt stays at the source.
        return bool(
            source.get('manual_speaker_assignments')
            or any(
                s.get('speaker_label_source') in ('manual', 'carried')
                for s in (source.get('transcript_segments') or [])
            )
        )

    # Reserve every manually-tagged id before any renumbering runs, so an
    # untagged source's reallocated voices land ABOVE the tagged range — a
    # renumbered voice can never collide with a manual voice's id.
    for conv in conversations:
        if source_has_manual_tags(conv):
            allocator.hydrate_receipt(conv.get('manual_speaker_assignments'))
            allocator.hydrate(conv.get('transcript_segments') or [])

    seen_segment_ids: set[str] = set()

    def copy_segment(segment, source):
        copied = copy.deepcopy(segment)
        seg_id = copied.get('id')
        if seg_id:
            if seg_id in seen_segment_ids:
                copied['id'] = str(uuid.uuid4())
            seen_segment_ids.add(copied['id'])
        speaker_id = copied.get('speaker_id')
        if (
            isinstance(speaker_id, (int, str))
            and str(speaker_id).isdigit()
            and int(speaker_id) != OMI_SPEAKER_ID_SENTINEL
        ):
            if not copied.get('speaker_id_scope'):
                # Unidentified legacy inputs cannot establish a new voice scope.
                if source.get('id'):
                    copied['speaker_id_scope'] = f"legacy-conversation:{source['id']}:{int(speaker_id)}"
            # Renumber is per-source, not global: only an untagged source's
            # voices are reallocated, so they can't collide with a manually
            # tagged voice from another conversation.
            if not source_has_manual_tags(source) and copied.get('speaker_id_scope'):
                copied['speaker_id'] = int(speaker_id)
                allocator.assign(copied)
        return copied

    for i, conv in enumerate(conversations):
        # `.get(key, [])`/`.get(key, 0)` only fall back when the key is absent.
        # A doc persisted with an explicit `transcript_segments: None` (or a
        # segment with an explicit `start`/`end: None`) still returns None here,
        # which crashes the list comprehension / arithmetic below.
        segments = conv.get("transcript_segments") or []

        if i == 0:
            # First conversation - use segments as-is
            merged.extend([copy_segment(s, conv) for s in segments])
            if segments:
                cumulative_offset = max((s.get("end") or 0) for s in segments)
            elif conv.get("finished_at") and conv.get("started_at"):
                cumulative_offset = (conv["finished_at"] - conv["started_at"]).total_seconds()
        else:
            # Calculate gap from previous conversation
            prev_finished = conversations[i - 1].get("finished_at")
            curr_started = conv.get("started_at")

            gap = 0.0
            if prev_finished and curr_started:
                gap = max(0, (curr_started - prev_finished).total_seconds())

            offset = cumulative_offset + gap
            origin = conversations[0].get("started_at")
            if origin is not None and curr_started is not None:
                offset = (curr_started - origin).total_seconds()

            # Adjust timestamps for this conversation's segments
            for seg in segments:
                seg_copy = copy_segment(seg, conv)
                seg_copy["start"] = (seg.get("start") or 0) + offset
                seg_copy["end"] = (seg.get("end") or 0) + offset
                merged.append(seg_copy)

            # Update cumulative offset for next conversation
            if segments:
                cumulative_offset = offset + max((s.get("end") or 0) for s in segments)
            elif conv.get("finished_at") and conv.get("started_at"):
                duration = (conv["finished_at"] - conv["started_at"]).total_seconds()
                cumulative_offset = offset + duration

    # Origin-based offsets interleave overlapping sources; keep the transcript chronological
    # (stable, so equal starts keep their source order).
    order = sorted(range(len(merged)), key=lambda index: merged[index].get("start") or 0)
    position = {index: rank for rank, index in enumerate(order)}
    placements, first = [], 0
    for conv in conversations:
        count = len(conv.get("transcript_segments") or [])
        placements.append([position[index] for index in range(first, first + count)])
        first += count
    return [merged[index] for index in order], placements


def _resolve_merged_finished_at(sorted_convs: List[Dict]) -> Optional[datetime]:
    """Return the latest real ``finished_at`` among sources, or None if none has one.

    ``max(c.get("finished_at") or _UTC_MIN for c in sorted_convs)`` used to leak
    the ``_UTC_MIN`` (year 0001) sentinel straight into the merged conversation's
    ``finished_at`` field whenever every source had ``finished_at: None`` — the
    sentinel exists to keep comparisons total, not to become persisted data.
    """
    candidates = [c.get("finished_at") for c in sorted_convs if c.get("finished_at")]
    return max(candidates) if candidates else None


def _collect_all_photos(uid: str, conversations: List[Dict]) -> List[Dict]:
    """
    Fetch and merge photos from all conversation subcollections.

    Strategy:
    - Fetch photos from each conversation's subcollection
    - Deduplicate by photo ID
    - Sort by created_at

    Args:
        uid: User ID
        conversations: List of conversation dictionaries

    Returns:
        List of photo dictionaries
    """
    all_photos = []
    seen_ids = set()

    for conv in conversations:
        photos = conversations_db.get_conversation_photos(uid, conv["id"])
        for photo in photos:
            photo_id = photo.get("id")
            if photo_id and photo_id not in seen_ids:
                all_photos.append(photo)
                seen_ids.add(photo_id)

    # Sort by creation time with a uniform tz-aware UTC key. Missing or malformed
    # created_at values are retained and ordered first, with structured metrics.
    all_photos.sort(key=_photo_created_at_sort_key)
    return all_photos


def _owns_audio_file(conversation: Dict, audio_file: Dict) -> bool:
    """The file's chunks are stored under the conversation itself, not under a recording it references."""
    return not audio_file.get('recording_id') and audio_file.get('conversation_id') == conversation['id']


def _copy_audio_chunks_for_merge(
    uid: str,
    conversations: List[Dict],
    new_conversation_id: str,
    *,
    strict: bool = False,
    skip_existing: bool = False,
    deletion_attempt: Optional[int] = None,
) -> List[AudioFile]:
    """
    Copy source audio and build AudioFile records under the merged conversation.

    Single and batch filenames preserve absolute Unix timestamps. Framed batches
    also need a new receipt because their playback times come from the manifest
    that will be deleted with the source.

    Args:
        uid: User ID
        conversations: List of conversation dictionaries (sorted by started_at)
        new_conversation_id: ID for the new merged conversation
        skip_existing: Sync bridges re-run for every late append to a donor. Skip a
            destination that already holds the same bytes, and create/replace only under a
            generation precondition so concurrent bridges never mutate one object twice.
        deletion_attempt: Set, to the attempt number, when the caller deletes the sources next.
            Every source is then listed before anything is copied, and stored audio the listing
            skipped must be covered by another copy or the merge stops with its sources intact.
            Audio that only its time covers is stored under the new conversation as well.

    Returns:
        List of AudioFile objects
    """
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    has_chunks = False
    canonical_bucket = canonical_regional_bucket()
    # Stored PCM chunks stay in their listed bucket. Canonical raw packs carry
    # source-bound custody metadata and must be projected to ordinary PCM chunks.
    buckets: Dict[str, Any] = {private_cloud_sync_bucket: bucket}
    existing_by_bucket: Dict[str, Dict[str, Any]] = {}

    def existing_in(name: str) -> Dict[str, Any]:
        if name not in buckets:
            buckets[name] = _get_storage_client().bucket(name)
        if name not in existing_by_bucket:
            existing_by_bucket[name] = {
                blob.name: blob for blob in buckets[name].list_blobs(prefix=f"chunks/{uid}/{new_conversation_id}/")
            }
        return existing_by_bucket[name]

    if skip_existing:
        existing_in(private_cloud_sync_bucket)

    def listing(conv_id: str, **collect: Any) -> List[Dict]:
        # A copy failure here must propagate, not be swallowed. perform_merge_async deletes every
        # source conversation's original audio chunks (step 9) after this returns, so a swallowed
        # failure — while has_chunks may already be True from an earlier source — would let that
        # deletion destroy audio that was never copied anywhere. Raising instead aborts the merge
        # into _handle_merge_failure, which runs before any source is deleted. For the same reason a
        # failed raw-archive listing raises rather than returning only the legacy chunks.
        identity = {'source_identity': True} if skip_existing else {}
        return list_audio_chunks(uid, conv_id, require_archive=True, source_metadata=True, **identity, **collect)

    checked: List[Tuple[List[Dict], List[Dict]]] = []
    carried: List[List[Dict]] = []
    if deletion_attempt is not None:
        for conv in conversations:
            skipped: List[Dict] = []
            checked.append((listing(conv["id"], skipped=skipped), skipped))
        carried = require_skipped_audio_covered(
            checked,
            attempt=deletion_attempt,
            read_chunk=lambda chunk: stored_chunk_pcm(
                _get_storage_client().bucket(chunk.get('bucket') or private_cloud_sync_bucket), uid, chunk
            ),
        )

    copied_projections: Dict[Tuple[str, str], AudioReceipt] = {}
    for index, conv in enumerate(conversations):
        conv_id = conv["id"]
        for chunk in checked[index][0] if checked else listing(conv_id):
            has_chunks = True
            if canonical_bucket and chunk.get('bucket') == canonical_bucket:
                _merge_regional_raw_chunk(uid, conv_id, new_conversation_id, chunk)
                continue
            # A primary-bucket raw-live chunk is named by its digest, not a timestamp: a plain copy
            # would land under a name audio_chunk_entry cannot parse, so decode it like a regional one.
            if str(chunk.get('path', '')).startswith(f'raw-live/{uid}/'):
                _merge_regional_raw_chunk(uid, conv_id, new_conversation_id, chunk)
                continue

            # Preserve original filename (handles both single and batch blob naming)
            original_filename = chunk["path"].split("/")[-1]
            new_path = f"chunks/{uid}/{new_conversation_id}/{original_filename}"
            name = chunk.get('bucket') or private_cloud_sync_bucket
            if name not in buckets:
                buckets[name] = _get_storage_client().bucket(name)
            target = buckets[name]
            if 'framed_receipt' in chunk.get('metadata', {}):
                # One projection can have several disjoint spans. Copy its complete window only once.
                key = (name, chunk['path'])
                if key not in copied_projections:
                    copied_projections[key] = _merge_framed_projection(uid, new_conversation_id, target, bucket, chunk)
                continue
            source_blob = target.blob(chunk["path"])
            if not skip_existing:
                _copy_chunk_with_backoff(uid, target, source_blob, new_path, source_generation=chunk.get('generation'))
            else:
                identity = _copied_source_identity(chunk)
                _copy_bridge_chunk(uid, target, source_blob, new_path, identity, existing_in(name).get(new_path))

    # Audio the listing left out. No playback reader finds these copies.
    if checked:
        from utils.conversations.merge_carried_audio import carry_audio

        unlisted = [item for items in carried for item in items]
        private = _get_storage_client().bucket(private_cloud_sync_bucket)
        carry_audio(
            uid,
            new_conversation_id,
            unlisted,
            [conv["id"] for conv in conversations],
            private,
            copied_projections.values(),
        )

    # Create AudioFile records from copied chunks
    files: List[AudioFile] = []
    if has_chunks:
        try:
            files = conversations_db.create_audio_files_from_chunks(uid, new_conversation_id)
        except Exception as e:
            if strict:
                raise
            logger.error(f"Error creating audio files: {e}")
        # Copied audio that yields no AudioFile is unplayable; a strict caller deletes the
        # sources next, so abort here instead of destroying the only playable copy.
        if strict and not files:
            raise RuntimeError('merge copied audio but produced no playable AudioFile')
    return files


def _merge_framed_projection(uid: str, target_id: str, bucket: Any, private_bucket: Any, chunk: Dict) -> AudioReceipt:
    """Return the source pins only after both the target capture and its projection have committed."""
    pcm = stored_chunk_pcm(bucket, uid, chunk)
    if pcm is None:
        raise ValueError('unreadable framed projection')
    source = AudioReceipt(**json.loads(chunk['metadata']['framed_receipt']))
    receipt = copy_framed_capture(uid, source, target_id)
    upload_projection(
        bucket,
        private_bucket,
        uid,
        target_id,
        [{'data': pcm, 'custody_receipt': receipt.to_dict()}],
        'enhanced' if chunk['path'].endswith('.enc') else 'standard',
        receipt.sample_rate,
        owner_storage_write_gate,
    )
    return source


def _merge_regional_raw_chunk(uid: str, source_id: str, target_id: str, chunk: Dict) -> None:
    """Read the committed generation and write playback PCM under the target's normal chunk prefix."""
    from utils.other.storage import download_audio_chunks_and_merge, upload_audio_chunks_batch

    timestamp = chunk['timestamp']
    span = chunk['span']
    pcm = download_audio_chunks_and_merge(
        uid,
        source_id,
        [timestamp],
        fill_gaps=False,
        sample_rate=span['sample_rate'],
        listed_chunks=[chunk],
        strict_sources=True,
    )
    if len(pcm) != span['samples'] * 2:
        raise ValueError('regional raw-live merge projection did not preserve the complete span')
    upload_audio_chunks_batch([{'timestamp': timestamp, 'data': pcm, 'span': span}], uid, target_id)


# GCS sustains about one mutation per second on one object name; a 429 there is
# the per-object limit, so back off past it rather than failing the whole job.
_COPY_RATE_LIMIT_ATTEMPTS = 4
_COPY_RATE_LIMIT_BASE_SECONDS = 1.0


def _copy_chunk_with_backoff(
    uid: str,
    bucket: Any,
    source_blob: Any,
    new_path: str,
    *,
    if_generation_match: Optional[int] = None,
    source_generation: Optional[int] = None,
    bridge: bool = False,
) -> None:
    """Copy one object, retrying only GCS 429 with bounded equal-jitter backoff.

    ``source_generation`` is the version the listing saw. A merge deletes the sources on the strength
    of that version, so a source replaced since then fails the copy instead of being copied.
    """
    preconditions: Dict[str, Any] = {}
    if if_generation_match is not None:
        preconditions['if_generation_match'] = if_generation_match
    if source_generation is not None:
        preconditions['if_source_generation_match'] = int(source_generation)
    if preconditions:
        # retry=None: the library's conditional policy would otherwise
        # retry 429 for up to two minutes, unbounded and uncounted.
        preconditions['retry'] = None
    for attempt in range(1, _COPY_RATE_LIMIT_ATTEMPTS + 1):
        try:
            with owner_storage_write_gate(uid, bucket):
                bucket.copy_blob(source_blob, bucket, new_path, **preconditions)
        except google_exceptions.TooManyRequests:
            if bridge:
                OMI_SYNC_BRIDGE_AUDIO_COPY_TOTAL.labels(outcome='rate_limited').inc()
            if attempt >= _COPY_RATE_LIMIT_ATTEMPTS:
                raise
            high = _COPY_RATE_LIMIT_BASE_SECONDS * (2 ** (attempt - 1))
            time.sleep(high / 2 + random.random() * high / 2)
            continue
        if bridge:
            OMI_SYNC_BRIDGE_AUDIO_COPY_TOTAL.labels(outcome='copied').inc()
        return


def _copied_source_identity(chunk: Dict) -> Dict:
    """Checksum and size of the object copy_blob actually reads.

    The copy reads the listed object in the bucket it was listed from, so the
    listing's own checksum describes exactly the copied bytes.
    """
    return {'crc32c': chunk.get('crc32c'), 'size': chunk.get('size'), 'generation': chunk.get('generation')}


def _same_object(blob: Any, identity: Dict) -> bool:
    crc32c = identity.get('crc32c')
    return (
        bool(crc32c) and getattr(blob, 'crc32c', None) == crc32c and getattr(blob, 'size', None) == identity.get('size')
    )


def _copy_bridge_chunk(uid: str, bucket: Any, source_blob: Any, new_path: str, identity: Dict, current: Any) -> None:
    """Idempotent bridge copy: skip identical bytes, never overwrite a concurrent writer."""
    if current is not None and _same_object(current, identity):
        OMI_SYNC_BRIDGE_AUDIO_COPY_TOTAL.labels(outcome='skipped').inc()
        return
    try:
        # Generation 0 means "create only"; otherwise replace exactly the version listed.
        # A GCS listing always carries a generation; None (test doubles only) keeps
        # the pre-idempotency unconditional copy.
        generation = getattr(current, 'generation', None) if current is not None else 0
        _copy_chunk_with_backoff(
            uid,
            bucket,
            source_blob,
            new_path,
            if_generation_match=generation,
            source_generation=identity.get('generation'),
            bridge=True,
        )
    except google_exceptions.PreconditionFailed:
        winner = bucket.get_blob(new_path, retry=None)
        # Archive packs list no checksum; their capture-named object of the same size
        # is the same pack another bridge copied a moment ago.
        unverifiable = not identity.get('crc32c') and getattr(winner, 'size', None) == identity.get('size')
        if winner is None or not (_same_object(winner, identity) or unverifiable):
            raise
        OMI_SYNC_BRIDGE_AUDIO_COPY_TOTAL.labels(outcome='raced').inc()


def _determine_visibility(conversations: List[Dict]) -> str:
    """
    Determine visibility for merged conversation.

    Strategy: Most restrictive wins (private > shared > public)
    """
    visibility_priority = {"private": 0, "shared": 1, "public": 2}

    min_priority = 2  # Start with least restrictive (public)
    min_visibility = "public"

    for conv in conversations:
        vis = conv.get("visibility", "private")
        priority = visibility_priority.get(vis, 0)
        if priority < min_priority:
            min_priority = priority
            min_visibility = vis

    return min_visibility


def _shared_client_device_provenance(
    conversations: List[Dict],
) -> Tuple[Optional[str], Optional[str]]:
    """Return capture provenance only when every merged conversation agrees.

    A merged conversation can represent multiple devices. Assigning one source
    device to that output would make a cross-device capture appear in the wrong
    device-scoped memory view, so mixed or missing provenance stays unknown.
    """
    provenance = {
        (conversation.get("client_device_id"), conversation.get("client_platform")) for conversation in conversations
    }
    if len(provenance) != 1:
        return None, None
    client_device_id, client_platform = provenance.pop()
    if not client_device_id or not client_platform:
        return None, None
    return client_device_id, client_platform


def _sync_source_task_reminder(
    *,
    user_id: str,
    action_item_id: str,
    description: str,
    completed: bool,
    due_at: Any,
) -> None:
    """Lazily resolve FCM reminder sync so merge cleanup does not import it until needed.

    ``utils.notifications`` pulls Firebase Admin and token lookup. Constructing that
    stack at call time is what sent hermetic sync-bridge tests to the GCE metadata
    server after #15177 imported it unconditionally. Resolve it only when an open
    dated task actually needs a cancel, and keep the name on this module so tests
    can inject a fake without widening the network fence.
    """
    from utils.notifications import sync_action_item_reminder

    sync_action_item_reminder(
        user_id=user_id,
        action_item_id=action_item_id,
        description=description,
        completed=completed,
        due_at=due_at,
    )


def _cancel_open_dated_task_reminders(uid: str, items: List[Dict]) -> None:
    """Best-effort cancel of client-scheduled reminders for rows just deleted.

    Isolated from the task-store mutation: a delivery failure must not fail merge
    or sync-bridge cleanup after the rows are already gone. Same split as
    ``process_conversation._write_action_items``.
    """
    for item in items:
        if item.get('due_at') and not item.get('completed'):
            _sync_source_task_reminder(
                user_id=uid,
                action_item_id=item['id'],
                description='',
                completed=True,
                due_at=None,
            )


def _keep_touched_tasks(uid: str, source_id: str, target_id: str, *, removing: bool = False) -> List[Dict]:
    """Give the tasks its owner touched to the merged conversation. Returns the source's other tasks."""
    from utils.conversations.action_item_refresh import carry_touched

    copies, rest = carry_touched(uid, source_id, target_id, removing=removing)
    _forget_deleted_tasks(uid, target_id, copies)
    return rest


def _delete_conversation_tasks(uid: str, conversation_id: str, merged_into: Optional[str] = None) -> None:
    """Delete a conversation's tasks with their reminders and vectors. Raises only if a task may still be there.

    A merge source first gives the tasks its owner touched to the merged conversation.
    """
    # Import here to avoid circular imports
    import database.action_items as action_items_db

    if merged_into:
        _forget_deleted_tasks(
            uid, conversation_id, _keep_touched_tasks(uid, conversation_id, merged_into, removing=True)
        )
        return
    # Read them first: a deleted row can still own a client-scheduled reminder, and the client only cancels
    # it on the deletion data message (#5085), so the merge has to send one per open dated task, like the
    # conversation delete path does.
    items = action_items_db.get_action_items_by_conversation(uid, conversation_id)
    action_items_db.delete_action_items_for_conversation(uid, conversation_id)
    _forget_deleted_tasks(uid, conversation_id, items)


def _cancel_kept_task_reminders(uid: str, conversation_id: str) -> None:
    """No list shows the tasks of a deleted conversation, so the phone does not remind of them either."""
    import database.action_items as action_items_db

    try:
        _cancel_open_dated_task_reminders(uid, action_items_db.get_action_items_by_conversation(uid, conversation_id))
    except Exception as e:
        logger.error(f"Error cancelling task reminders for {conversation_id}: {e}")


def _forget_deleted_tasks(uid: str, conversation_id: str, items: List[Dict]) -> None:
    try:
        _cancel_open_dated_task_reminders(uid, items)
    except Exception as e:
        logger.error(f"Error cancelling task reminders for {conversation_id}: {e}")
    # The rows are gone from Firestore but their Pinecone vectors would survive as ghosts:
    # find_similar_action_items feeds the extraction prompt so the LLM can suppress duplicate
    # tasks, and a deleted task's vector makes a real new task look like a duplicate.
    try:
        if items:
            delete_action_item_vectors_batch(uid, [item['id'] for item in items])
    except Exception as e:
        logger.error(f"Error deleting task vectors for {conversation_id}: {e}")


def _says_deleted_words(uid: str, merged_id: str, source_ids: Sequence[str]) -> Callable[[Dict], Optional[bool]]:
    """Whether a merged task repeats words of a source that is deleted by now. None if nobody can tell."""

    @functools.cache
    def living() -> Optional[Set[str]]:
        rows = [conversations_db.get_conversation(uid, cid) for cid in kept()]
        words = [segment.get('id') for row in rows if row for segment in row.get('transcript_segments') or []]
        # A segment without its own id got another one in the merge, so its task looks like a deleted one's.
        return set(words) if all(rows) and all(words) else None

    @functools.cache
    def kept() -> List[str]:
        return [cid for cid in source_ids if not conversation_tombstones.is_deleted(uid, cid)]

    def said(task: Dict) -> Optional[bool]:
        heard = task.get('provenance')
        if not heard or len(kept()) == len(source_ids):
            return False  # Its owner wrote it, or no source is deleted.
        # Its owner can add the same task from an unrelated conversation to this one. It then names both.
        here = [ref for ref in heard if ref.get('id') in (merged_id, *source_ids)]
        words = {word for ref in here for word in ref.get('transcript_segment_ids') or []}
        return None if not words or living() is None else not words <= living()

    return said


def retract_sync_bridge_source(uid: str, source_id: str) -> None:
    """Retract derived data, retaining redirect/audio; propagate failures for retry."""
    _delete_conversation_and_related_data(uid, source_id, retain_capture=True)


def copy_sync_bridge_audio(uid: str, source_id: str, target_id: str) -> None:
    """Copy retained donor audio strictly; never checkpoint a failed copy."""
    bucket = _get_storage_client().bucket(private_cloud_sync_bucket)
    with audio_storage.sync_audio_writer(uid, target_id, bucket, bridge=True):
        _copy_audio_chunks_for_merge(uid, [{'id': source_id}], target_id, strict=True, skip_existing=True)


def _purge_rederive_priors(uid: str, conversation_ids: list) -> None:
    conversations_v3_backfill_runs.purge_conversation_priors(uid, conversation_ids, 'deleted')


def _go_bound(uid: str, conversation_id: str) -> bool:
    row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=[GO_SESSION_BINDING])
    return bool(row and row.get(GO_SESSION_BINDING))


def _erase_later() -> Dict[str, bool]:
    """A merge's own removals owe later audio erasures, as a delete does, where those tasks are dispatched."""
    return {'erase_later': True} if is_conversation_batch_purge_dispatch_configured() is True else {}


def _delete_document(uid: str, conversation_id: str, merged_into: Optional[str], merge_claim=None) -> None:
    if merged_into:
        conversations_db.delete_conversation(
            uid,
            conversation_id,
            merged_into=merged_into,
            **_erase_later(),
            **({'merge_claim': merge_claim} if merge_claim else {}),
        )
    else:
        conversations_db.delete_conversation(uid, conversation_id)


def hide_held_voice_samples(uid: str, conversation_id: str) -> None:
    """A delete accepted under a legal hold hides the voices taught from the conversation and erases nothing."""
    if not conversation_tombstones.erases_voice_samples(uid, conversation_id):
        return
    fields = ['sync_merged_from', 'external_data', 'v3_recording_ids', 'recording_pieces']
    row = conversations_db.get_conversation_raw_snapshot(uid, conversation_id, field_paths=fields) or {}
    joined_ids = row.get('sync_merged_from') or []
    delete_voice_samples_taught_from(uid, [conversation_id, *joined_ids], retain=True, **_merged_by_hand(row))


def delete_conversation_with_sync_sources(
    uid: str,
    conversation_id: str,
    *,
    merged_into: Optional[str] = None,
    merge_claim=None,
    cleanup=None,
    conversation_row: Optional[Dict] = None,
    claimed_sources: Optional[List[str]] = None,
) -> None:
    """User/source deletion owns retained bridge artifacts, unlike raw DB deletion."""
    # Reuse the lake purge's raw inventory and claims after it removes the transcript object.
    row = (
        conversation_row
        if conversation_row is not None
        else read_product_conversation(
            # A merged source was copied already, and an interrupted delete can have taken its transcript.
            conversations_db.get_conversation_raw_snapshot if merged_into else conversations_db.get_conversation,
            uid,
            conversation_id,
        )
        or {}
    )
    if claimed_sources is None:
        listed = (
            conversation_tombstones.source_list(row.get('sync_merged_from'))
            if merged_into
            else merged_sources.named_by(row)
        )
        claimed_sources = merged_sources.claim(uid, conversation_id, listed, merging=merged_into)
    row = {**row, 'sync_merged_from': claimed_sources}
    # A stopped attempt can have a prior before the row is stamped. Use the requested ID even
    # on a retry without row metadata, and purge the known lineage before deleting its rows.
    _purge_rederive_priors(uid, [conversation_id, *claimed_sources])
    # A merge keeps the words, so it keeps the voices taught from them. If the marker does not say, neither do theirs.
    voice_samples_too = None if merged_into else conversation_tombstones.erases_voice_samples(uid, conversation_id)
    sources = [source_id for source_id in claimed_sources if source_id != conversation_id]
    # Read before the row goes: a repeat finds the same answer until the erasure is settled.
    scope = None
    if sources and not merged_into:
        store = conversation_tombstones.db
        scope = conversation_tombstones.owner_scope(uid, conversation_id, firestore_client=store)
    for source_id in sources:
        erase_claimed_source(
            uid,
            source_id,
            voice_samples_too,
            merged_into,
            scope=scope,
            source_of=conversation_id,
            **({'cleanup': merge_claim or cleanup} if merge_claim or cleanup else {}),
        )
    if voice_samples_too:
        delete_voice_samples_taught_from(uid, [conversation_id, *claimed_sources], **_merged_by_hand(row))
    record_destination(uid, conversation_id, row, merged_into)
    _delete_document(uid, conversation_id, merged_into, merge_claim or cleanup)
    record_survivor_deleted(uid, conversation_id, row)

    folder_id = row.get('folder_id')
    if folder_id:
        # conversation_count is derived state the folder tabs render. Nothing
        # else recomputes it after a delete, so a folder keeps counting a
        # conversation the user removed.
        try:
            from database.folders import update_folder_conversation_count

            update_folder_conversation_count(uid, str(folder_id))
        except Exception as e:
            logger.error(f"Error refreshing folder {folder_id} count after deleting {conversation_id}: {e}")


def _kept_by(scope: Optional['conversation_tombstones.DeleteScope']) -> Dict[str, bool]:
    """What the delete of a merged conversation leaves of its sources. If its scope is unknown, it leaves both."""
    if scope is None:
        logger.info('event=conversation_merge_source outcome=source_delete_scope_unknown')
    if scope is conversation_tombstones.DeleteScope.EVERYTHING:
        return {}
    return {'keep_tasks': True, 'keep_memories': scope is not conversation_tombstones.DeleteScope.WITH_MEMORIES}


def erase_claimed_source(uid, source_id, voice_samples_too, merged_into=None, *, scope=None, source_of, cleanup=None):
    # Erasure must invalidate the donor's custody fence before any
    # prefix is removed. Leave the cascade retryable on write failure.
    # A merge keeps a Go-bound donor's words, and a tombstone would purge them.
    if not (merged_into and _go_bound(uid, source_id)):
        conversation_tombstones.record_deletion(
            uid,
            source_id,
            voice_samples_too=voice_samples_too,
            **({'kept_by_merge': True} if merged_into else {}),
        )
    kept = {} if merged_into else _kept_by(scope)
    if cleanup is not None:
        kept['cleanup'] = cleanup
    _delete_conversation_and_related_data(
        uid, source_id, purge_sync_sources=False, merged_into=merged_into, source_of=source_of, **kept
    )


def _delete_conversation_and_related_data(
    uid: str,
    conversation_id: str,
    *,
    on_authoritative_retraction: Optional[Callable[[], None]] = None,
    historical_source_ids: Optional[Set[str]] = None,
    retain_capture: bool = False,
    purge_sync_sources: bool = True,
    merged_into: Optional[str] = None,
    merge_claim=None,
    cleanup=None,
    source_of: Optional[str] = None,
    keep_memories: bool = False,
    keep_tasks: bool = False,
) -> None:
    """
    Delete a conversation and all its generated/related data.

    Deletes:
    - Memories linked to this conversation, unless ``keep_memories``
    - Action items linked to this conversation (standalone collection), unless ``keep_tasks``
    - Photos subcollection
    - Audio chunks in GCS
    - Vector embedding
    - Conversation document
    """
    if merged_into and not retain_capture:
        retain_capture = fence_record_audio_removal(
            uid, conversation_id, **({'merge_claim': merge_claim} if merge_claim else {})
        )
    try:
        memory_service = MemoryService(db_client=firestore_db)
        skip_retraction = keep_memories or retraction_can_be_skipped(
            uid,
            conversation_id,
            memory_service=memory_service,
            db_client=firestore_db,
            historical_source_ids=historical_source_ids,
        )
        if not skip_retraction:
            # retain_capture is the sync-bridge path: derived-data cleanup for a
            # conversation the same assignment already tombstoned. That must not
            # take the exclusive per-account destructive gate.
            retract_kwargs: dict[str, Any] = {}
            if retain_capture:
                retract_kwargs['claim_destructive_gate'] = False
            if on_authoritative_retraction is None:
                memory_service.retract_conversation_memories(uid, conversation_id, **retract_kwargs)
            else:
                memory_service.retract_conversation_memories(
                    uid,
                    conversation_id,
                    on_authoritative_commit=on_authoritative_retraction,
                    **retract_kwargs,
                )
        elif on_authoritative_retraction is not None:
            # Nothing to retract, but everything below this point still destroys
            # source state, so failure handling must treat the source as started.
            on_authoritative_retraction()
    except Exception as e:
        logger.error(f"Error deleting memories for {conversation_id}: {e}")
        # Every account uses canonical source retraction.  Source deletion must
        # stop if that authority is unavailable or active memories could retain
        # evidence that points at a deleted conversation.
        raise

    owner_source = not purge_sync_sources and not merged_into and not retain_capture
    try:
        if keep_tasks:
            _cancel_kept_task_reminders(uid, conversation_id)
        else:
            _delete_conversation_tasks(uid, conversation_id, merged_into)
    except Exception as e:
        logger.error(f"Error deleting action items for {conversation_id}: {e}")
        if retain_capture or merged_into or owner_source:
            raise

    if retain_capture:
        redis_db.clear_conversation_share_keys(conversation_id, uid=uid)
        # Sync bridges retain redirect tombstones and original audio: another
        # in-flight worker may still be uploading to that immutable source ID.
        # Propagate errors so the durable ancestry can replay cleanup on retry.
        delete_vector(uid, conversation_id)
        delete_for("merge", conversations_db._delete_conversation_search_index, uid, conversation_id)
        return

    try:
        # Delete photos subcollection
        conversations_db.delete_conversation_photos(uid, conversation_id)
    except Exception as e:
        if owner_source:
            raise
        logger.error(f"Error deleting photos for {conversation_id}: {e}")

    try:
        if merged_into:
            delete_conversation_audio_files(
                uid,
                conversation_id,
                merged_into=merged_into,
                keep_shared_originals=released_audio_purge_paused(),
                **({'source_of': source_of} if source_of else {}),
                **({'merge_claim': merge_claim or cleanup} if merge_claim or cleanup else {}),
            )
        else:
            # The owner's look at the conversation that had taken this one in passes over what names only this one.
            asked = {'owner_delete': True, 'source_of': source_of} if source_of else {}
            keep = bool(source_of) or released_audio_purge_paused()
            delete_conversation_audio_files(uid, conversation_id, keep_shared_originals=keep, **asked)
    except Exception as e:
        if merged_into or owner_source:
            raise
        logger.error(f"Error deleting audio files for {conversation_id}: {e}")

    try:
        # Delete vector embedding
        delete_vector(uid, conversation_id)
    except Exception as e:
        if owner_source:
            raise
        logger.error(f"Error deleting vector for {conversation_id}: {e}")

    try:
        # Purge retained bridge sources only for a real source/user deletion.
        # Rollback of a newly created merge target still uses raw DB deletion.
        if purge_sync_sources:
            if merged_into:
                delete_conversation_with_sync_sources(
                    uid,
                    conversation_id,
                    merged_into=merged_into,
                    **({'cleanup': cleanup} if cleanup else {}),
                    **({'merge_claim': merge_claim} if merge_claim else {}),
                )
            else:
                delete_conversation_with_sync_sources(uid, conversation_id)
        else:
            _delete_document(uid, conversation_id, merged_into)
        redis_db.clear_conversation_share_keys(conversation_id, uid=uid)
    except Exception as e:
        if merged_into or owner_source:
            raise
        logger.error(f"Error deleting conversation {conversation_id}: {e}")


def cleanup_failed_merge_target(
    uid: str, merged_conversation_id: str, source_ids: Sequence[str], *, claim: Any = None
) -> bool:
    """Retract merged-target memories and remove its tasks and artifacts. The sources' own tasks stay as they are.

    Returns True when cleanup completed. Canonical retraction failure aborts
    artifact deletion so live memories cannot be left dangling. Nor does it
    complete while a task or the row is left: the caller tries again.

    With a ``claim``, the transaction that deletes the row checks it again, and the sound stays. The rolled-back
    job then owes its removal (``merge_leftovers``), which deletes exact versions and only if nothing took this ID.
    """
    try:
        MemoryService(db_client=firestore_db).retract_conversation_memories(uid, merged_conversation_id)
    except Exception as e:
        logger.error(
            "Merge rollback aborted merged-target cleanup after canonical retraction failure",
            extra={
                "uid": uid,
                "merged_conversation_id": merged_conversation_id,
                "error": str(e),
            },
        )
        return False

    try:
        from database import action_item_refresh, action_items as action_items_db

        going = action_item_refresh.undo_merge(
            uid,
            merged_conversation_id,
            from_deleted=_says_deleted_words(uid, merged_conversation_id, source_ids),
            firestore_client=firestore_db,
        )
        # Before the rows go, so that an attempt that stops in between is repeated with the same tasks.
        _forget_deleted_tasks(uid, merged_conversation_id, going)
        action_items_db.delete_action_items_for_conversation(uid, merged_conversation_id)
    except Exception as e:
        logger.error(f"Error deleting merged conversation tasks for {merged_conversation_id}: {e}")
        return False

    try:
        conversations_db.delete_conversation_photos(uid, merged_conversation_id)
    except Exception as e:
        logger.error(f"Error deleting merged conversation photos for {merged_conversation_id}: {e}")
    if claim is None:
        try:
            delete_conversation_audio_files(
                uid, merged_conversation_id, keep_shared_originals=released_audio_purge_paused()
            )
        except Exception as e:
            logger.error(f"Error deleting merged conversation audio for {merged_conversation_id}: {e}")
    try:
        delete_vector(uid, merged_conversation_id)
    except Exception as e:
        logger.error(f"Error deleting merged conversation vector for {merged_conversation_id}: {e}")
    try:
        conversations_db.delete_conversation(
            uid, merged_conversation_id, **({'merge_claim': claim} if claim else _erase_later())
        )
    except Exception as e:
        logger.error(f"Error deleting merged conversation {merged_conversation_id}: {e}")
        return False
    redis_db.clear_conversation_share_keys(merged_conversation_id, uid=uid)
    return True


def _handle_merge_failure(
    uid: str,
    conversation_ids: List[str],
    *,
    merged_conversation_id: Optional[str] = None,
    failure_phase: MergeFailurePhase = MergeFailurePhase.BEFORE_SOURCE_DELETION,
) -> None:
    """
    Handle merge failure by resetting conversation statuses.

    Since source conversations were set to 'merging' status, we need to
    reset them back to 'completed' so the user can try again or continue using them.

    Before any source deletion, a processed merged target may be retracted and
    removed so duplicate memory sets cannot survive beside restored sources.
    After source deletion has started (even partially), the merged target is
    preserved and the failure is surfaced in logs.
    """
    logger.error(
        "Merge failed for conversations",
        extra={
            "uid": uid,
            "conversation_ids": conversation_ids,
            "merged_conversation_id": merged_conversation_id,
            "failure_phase": failure_phase.value,
        },
    )
    if merged_conversation_id:
        if failure_phase == MergeFailurePhase.BEFORE_SOURCE_DELETION:
            cleanup_failed_merge_target(uid, merged_conversation_id, conversation_ids)
        else:
            logger.error(
                "Preserving merged target after source deletion started",
                extra={
                    "uid": uid,
                    "merged_conversation_id": merged_conversation_id,
                    "failure_phase": failure_phase.value,
                },
            )
    for conv_id in conversation_ids:
        try:
            lifecycle_service.complete(uid, conv_id)
        except Exception as e:
            logger.error(f"Error resetting status for {conv_id}: {e}")


def delete_merged_source(uid: str, conversation_id: str, target_id: str, *, merge_claim=None, cleanup=None) -> None:
    """Replay the existing idempotent derived/source retraction for a sealed merge."""
    _delete_conversation_and_related_data(
        uid, conversation_id, merged_into=target_id, merge_claim=merge_claim, cleanup=cleanup
    )
    # Merge-source retirement also cleans the sibling ledger row (permitted under legal hold).
    conversations_db.delete_pipeline_ledger_row(uid, conversation_id, enforce_legal_hold=False)
