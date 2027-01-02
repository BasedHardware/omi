"""Conversation document persistence: read/write codecs, transcript decode,
visibility, and revision-checked lifecycle writes.

Transcript and detail fields are encrypted at rest, so every read and write must
pass through the prepare/encode paths here; durable mutations are also the
fail-open Typesense projection choke point. Hard delete purges Firestore only --
external artifact cleanup belongs to orchestrators (backend/database/ARCHITECTURE.md,
backend/docs/storing-conversations.md).
"""

from utils.conversations.index_delete_reason import delete_for
from utils.conversations import phase_shadow
from database import conversation_visibility_counts, processing_backlog, speaker_auto_enroll, capture_group_notes
from database.live_speaker_diagnostics import merge_owner_diagnostics as _merge_owner_diagnostics
from database.live_producer import LiveProducer, permits_flush
from database.conversation_epoch import EpochWriter, bump_conversation_epoch, bump_conversation_epochs
from database import conversation_merge_policy, recording_writes, recording_facts
from database import conversation_recorded_time, conversations_v3_backfill_runs, conversations_v3_fence
from database import conversation_markers, home_feed_writer, home_visibility_index, pipeline_ledger
from database.batch_privacy_masked_writes import masked_writes_enabled
from utils.conversations import summary_delivery, lifecycle_clocks, terminal_settled, recording_state
from utils.conversations.end_checkpoint_receipt import late_tail_patch
from utils.conversations.v3 import metrics as v3_metrics, policy as v3_policy
from utils.observability import transcript_omissions
from utils.observability.delivery import summary_terminal_outcome
from utils.sync import processing_hold, bridge_pending
from config.refactor_modes import serving_for, shadow_or_serve
from config.summary_guarantee import first_week_enabled, first_week_open, first_week_window_can_open
import copy
import hashlib
import json
import logging
import math
import os
import uuid
import zlib
from collections.abc import Mapping, Sequence
from functools import partial, wraps
from datetime import datetime, timedelta, timezone
from time import perf_counter_ns, time
from typing import List, Optional, Dict, Any, Callable, Literal, Tuple, overload
from database import chat_edits
from database import folders as folders_db
from database import users as users_db
from database.dream_dirty import after_write
from database.account_deletion_marker import account_deletion_document, account_deletion_firestore_client
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database.batch_account_authority_schema import account_recording_policy_denies, recording_policy_denies
from google.api_core.exceptions import AlreadyExists, Conflict, FailedPrecondition, NotFound
from database.conversation_queue_flow import stage_conversation_flow
from utils.observability.queue_flow_transaction import track_queue_transaction
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter, REGISTRY
from threading import Lock
from models.audio_file import AudioFile
from database.playback_list import (
    AudioFilesChanged,
    audio_files_revision,
    prepare_rebuilt_list,
    rebuild_playback_list as rebuild_playback_list,
)
from models.structured import Structured
from utils.summary_quality import clean_structured, stable_title, content_units, title_basis, valid_title
from utils.conversations.llm_input_dedupe import NOTES_OUTPUT_HASH, output_fingerprint
from database.audio_file_projection import finalize_audio_file_group as _finalize_audio_file_group
from models.note_claims import claim_references_segment
from models.client_processing import PROJECTION_FAMILY_FIELDS
from models.finalization_owner import REFUSAL as FINALIZATION_OWNER_REFUSAL, python_owns_finalization
from models.finalization_owner import HandedBackNotes, NotesHandbackUnavailable, current_handback
from models.conversation_enums import ConversationStatus
from database.conversation_disclosure import WITHDRAWAL_FIELDS, withdrawn
from models.pre_pairing_quarantine import PAIRING_READ_FIELDS, is_pre_pairing_quarantined
from utils.conversations.media_disclosure import PAIRING_FIELDS, pairing_allows, read_card
from models.conversation_photo import ConversationPhoto
from models.capture_window_proof import CaptureWindowProof
from models.transcript_segment import legacy_conversation_segment_id
from utils import encryption
from utils.conversation_page_cursor import BookmarkDict, decode_cursor, encode_cursor, query_scope
from config.firestore_read_levers import lever_enabled
from database import conversation_list_bookmarks as list_bookmarks
from config.recording_speakers import stamp_scope_index, with_creation_scope_index
from config.record_audio import record_identity
from utils.sync.stage import current_stage
from utils.conversations.fragment_visibility import is_completed_rule_discard, is_user_curated
from utils.conversations.fragment_visibility import SETTLING_FIELDS, is_settling_fragment
from utils.conversations.transcript_hash import (
    canonicalize_transcript_segments_for_storage,
    transcript_sha256_for_binding,
)
from utils.observability.speaker_identification import record_speaker_review
from utils.open_loops.extraction import OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, OPEN_LOOP_EXTRACTIONS_FIELD
from models.person_confidence import SOURCE_MANUAL
from utils.manual_speaker_assignments import (
    LIVE_TRANSCRIPT_REPLAY_RECEIPT_COMMIT_LIMIT,
    replay_receipt_commits,
    apply_manual_assignments,
    donor_selected_ids,
    validate_assignment_range,
    manual_assignment,
    merge_live_segments,
    normalize_rejection,
    remap_absorbed_receipt,
)
from utils.conversations.home_titles import (
    SUMMARY_DEBT_FIELDS,
    apply_user_title,
    PENDING_TITLE_STAND_IN,
    notes_pending,
    project_home,
    title_for_stability,
)
from utils.conversations import home_step, transcribing_hold
from database.mcp_read_queries import MCP_CONVERSATION_CARD_FIELD_PATHS, MCP_CONVERSATION_TRANSCRIPT_FIELD_PATHS
from database.quiet_check_retirement import restore_quiet_check_in_transaction, stop_quiet_check_for_conversation
from database import firestore_write_equality
from database import conversation_headroom, transcript_multipart, transcript_part_retirement, transcript_pointer
from utils.home_feed import list_transcript
from utils.home_feed.projection import DISPLAY_FIELDS, stamp as stamp_home_display
from database.transcript_pointer import (
    TranscriptSegmentsDecodeError,
    decode_stored_transcript as decode_transcript_segments_blob,
    run_preloaded_transactional,
    run_preloaded_transaction_with_contention_retry,
)

from ._client import db, delete_collection_recursive, get_firestore_client, run_transactional
from database.sync_assignment import (
    SyncAssignmentClock,
    SyncAssignmentDiscovery,
    encode_sync_assignment_plan,
    run_sync_assignment,
)
from database.sync_conversation_snapshot import read_redirected, resolve_snapshot
from database.sync_live_overlap import find_sync_live_overlap_candidates
from utils.sync.live_overlap import live_overlap_enabled
from .conversation_status_transitions import recovery_discard_payload
from .notes_identity import plan_notes_identity, stage_notes_identity, stage_notes_people
from .audio_timeline import group_playback_parts
from .capture_groups import CAPTURE_GROUP_FIELD, leave_capture_group, preserve_duplicate_hint, transcript_fingerprint
from .firestore_index_registry import (
    CONVERSATIONS_BY_STATUS_FINISHED_AFTER_QUERY,
)
from .firestore_read_metrics import FirestoreReadOutcome, FirestoreReadSite, record_document_read
from .firestore_read_origin import read_origin
from .conversation_revisions import SnapshotRow, firestore_revision_datetime
from .helpers import set_data_protection_level, prepare_for_write, prepare_for_read, with_photos
from .people_stats_cache import invalidate_people_stats_cache
from .read_boundary import parse_payload_strict
from database.account_deletion_policy import account_deletion_blocks_access, normalize_account_deletion_status
from utils.mcp_server import search_timing
from utils.other.list_budget import (
    ListReadBudget,
    ListReadBudgetExhausted,
    budgeted_document_get,
    budgeted_get_all,
    budgeted_stream_iter,
    indexed_list_reads_enabled,
)
from utils.other.portability_read import (
    check_portability_read,
    current_portability_read,
    iter_portability_guarded,
    verified_encrypted_read,
)
from config.transcription_final_pass import authoritative_for
import config.speaker_match_scores as match_scores
import config.owner_recognition_diagnostics as owner_diagnostics
import utils.firestore_document_size as document_size
from utils.other.playback_identity import retain_aliases
from utils.other.storage import list_audio_chunks
from utils.observability.fallback import record_fallback
from config.translation import resolve_ondemand_config
from database.translation_admission import TranslationReservation, reservation_is_current
from utils.llm.model_constants import LUNA_MODEL

logger = logging.getLogger(__name__)

from database.owner_edit_fields import ACTION_ITEMS_EDIT_REVISION, EVENTS_EDIT_REVISION

conversations_collection = 'conversations'


_LIFECYCLE_FIELDS = frozenset({'status', 'discarded'})
# Top-level fields behind the Typesense conversation projection (see
# utils/conversations/typesense_index.py). A generic update re-syncs the index
# only when it touches one of these roots — segment/photo/app-result writes
# never reach Typesense, so they must not pay for it.
_SEARCH_INDEXED_FIELD_ROOTS = frozenset(
    {
        'structured',
        'created_at',
        'started_at',
        'finished_at',
        'geolocation',
        'deleted_spans',
        'send_blocked_spans',
        'v3_recording_ids',
        'is_locked',
        'v3_audio_erased',
        'v3_audio_purge_pending',
    }
)
_PUBLIC_TRANSCRIPT_MAX_STORED_BYTES = 256 * 1024
_PUBLIC_TRANSCRIPT_MAX_DECODED_BYTES = 512 * 1024
_PUBLIC_TRANSCRIPT_MAX_SEGMENTS = 4096
_PUBLIC_TRANSCRIPT_MAX_SEGMENT_TEXT_CHARS = 24_000


def get_conversation_ids(uid: str) -> List[str]:
    """Return all conversation document IDs for a user without decrypting any fields.
    IDs-only projection (``select([])``) — used for bulk operations like account deletion where
    only the IDs are needed (e.g. to purge derived Pinecone vectors).
    """
    coll = db.collection('users').document(uid).collection(conversations_collection)
    return [doc.id for doc in coll.select([]).stream()]


# ******* ENCRYPTION HELPERS ******
# *********************************


def _decrypt_conversation_data(
    conversation_data: Dict[str, Any], uid: str, *, firestore_client=None, read_budget: Optional[ListReadBudget] = None
) -> Optional[Dict[str, Any]]:
    data = copy.deepcopy(conversation_data)
    if isinstance(data.get('transcript_segments'), dict):
        try:
            data['transcript_segments'] = decode_transcript_segments_blob(uid, data['transcript_segments'], True)
        except transcript_pointer.TranscriptBlobAbsent:
            return None
        except TranscriptSegmentsDecodeError:
            if current_portability_read() is not None:
                raise
            data['transcript_segments'] = []
    _reveal_match_scores_for_read(data, uid)

    if 'transcript_segments' not in data:
        _reveal_manual_speaker_assignments_for_read(data, uid)
        return data

    if current_portability_read() is not None:
        data['transcript_segments'] = _decode_transcript_segments_strict(
            uid,
            data['transcript_segments'],
            bool(data.get('transcript_segments_compressed')),
            require_decryption=True,
        )
        _reveal_manual_speaker_assignments_for_read(data, uid)
        from database.recurring_voice_privacy import filter_segments

        filter_segments(uid, data['transcript_segments'], firestore_client=firestore_client, read_budget=read_budget)
        return data

    if isinstance(data['transcript_segments'], str):
        try:
            decrypted_payload = encryption.decrypt(data['transcript_segments'], uid)
            if data.get('transcript_segments_compressed'):
                compressed_bytes = bytes.fromhex(decrypted_payload)
                decompressed_json = zlib.decompress(compressed_bytes).decode('utf-8')
                data['transcript_segments'] = json.loads(decompressed_json)
            # backward compatibility, will be removed soon
            else:
                data['transcript_segments'] = json.loads(decrypted_payload)
        except (json.JSONDecodeError, TypeError, zlib.error, ValueError) as e:
            logger.error(f"{e} {uid}")
            data['transcript_segments'] = []
    # backward compatibility, will be removed soon
    elif isinstance(data['transcript_segments'], bytes):
        try:
            compressed_bytes = data['transcript_segments']
            if data.get('transcript_segments_compressed'):
                decompressed_json = zlib.decompress(compressed_bytes).decode('utf-8')
                data['transcript_segments'] = json.loads(decompressed_json)
        except (json.JSONDecodeError, TypeError, zlib.error, ValueError) as e:
            logger.error(f"{e} {uid}")
            data['transcript_segments'] = []

    if isinstance(segments := data.get('transcript_segments'), list):
        from utils.conversations.speaker_grouping_storage import reveal_segments

        reveal_segments(segments, uid)
        from database.recurring_voice_privacy import filter_segments

        filter_segments(uid, segments, firestore_client=firestore_client, read_budget=read_budget)
    _reveal_manual_speaker_assignments_for_read(data, uid)
    return data


def _protect_json_value(value: Any, uid: str, level: str, *, compact: bool = False) -> Any:
    payload = json.dumps(value, ensure_ascii=False, separators=(',', ':')) if compact else json.dumps(value)
    compressed = zlib.compress(payload.encode('utf-8'))
    if encryption.uses_at_rest_encryption(level):
        return encryption.encrypt(compressed.hex(), uid)
    return compressed


def compact_inline_transcript(uid: str, blob: Any, level: str) -> bytes | str | None:
    """Keep the inline codec and protected speaker evidence, changing only JSON escaping and whitespace."""
    if level not in ('standard', 'enhanced') or not isinstance(blob, str if level == 'enhanced' else bytes):
        return None
    try:
        segments = decode_transcript_segments_blob(uid, blob, True, require_decryption=True)
        if transcript_multipart.has_recurring_links({'transcript_segments': segments}):
            return None
        packed = _protect_json_value(segments, uid, level, compact=True)
        if type(packed) is not type(blob) or len(packed) >= len(blob):
            return None
        decoded = decode_transcript_segments_blob(uid, packed, True, require_decryption=True)
        if json.dumps(decoded) == json.dumps(segments):
            return packed
    except Exception:
        # Keep the ordinary writer and its size refusal on any codec or verification fault.
        return None
    return None


def _reveal_json_value(raw: Any, uid: str, compressed: bool) -> Any:
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        payload = verified_encrypted_read(raw, encryption.decrypt(raw, uid))
        if compressed:
            return json.loads(zlib.decompress(bytes.fromhex(payload)).decode('utf-8'))
        return json.loads(payload)
    if isinstance(raw, bytes) and compressed:
        return json.loads(zlib.decompress(raw).decode('utf-8'))
    raise ValueError(f'undecodable json blob: {type(raw).__name__} compressed={compressed}')


def decode_manual_speaker_assignments(uid: str, raw: Any, compressed: bool) -> dict:
    if raw is None:
        return {}
    parsed = _reveal_json_value(raw, uid, compressed)
    if not isinstance(parsed, dict):
        if current_portability_read() is not None:
            raise ValueError(f'undecodable manual_speaker_assignments: parsed {type(parsed).__name__}')
        return {}
    return parsed


def _reveal_manual_speaker_assignments_for_read(data: Dict[str, Any], uid: str) -> None:
    if 'manual_speaker_assignments' not in data:
        return
    try:
        data['manual_speaker_assignments'] = decode_manual_speaker_assignments(
            uid, data.get('manual_speaker_assignments'), bool(data.get('manual_speaker_assignments_compressed'))
        )
    except (json.JSONDecodeError, TypeError, zlib.error, ValueError) as error:
        if current_portability_read() is not None:
            raise
        logger.error(f"{error} {uid}")
        data['manual_speaker_assignments'] = {}
    if data['manual_speaker_assignments'] and isinstance(segments := data.get('transcript_segments'), list):
        data['transcript_segments'] = apply_manual_assignments(segments, data['manual_speaker_assignments'])


def _reveal_match_scores_for_read(data: Dict[str, Any], uid: str) -> None:
    if match_scores.FIELD not in data:
        return
    try:
        data[match_scores.FIELD] = match_scores.normalize(_reveal_json_value(data[match_scores.FIELD], uid, True))
    except Exception:
        if current_portability_read() is not None:
            raise
        _drop_match_scores(data, 'malformed_doc')


def _drop_match_scores(data: dict, reason: str = 'other') -> None:
    data.pop(match_scores.FIELD, None)
    match_scores.record_failure(logger, reason=reason)


def guard_match_score_size(data: dict, existing: Optional[dict] = None, path: Optional[str] = None) -> None:
    """Optional scores cannot push the existing document towards Firestore's ceiling.
    Uses only the snapshot already read by the write owner. The 124 KiB
    headroom matches sync's existing budget and covers unknown SDK types.
    """
    if match_scores.FIELD not in data and match_scores.FIELD not in (existing or {}):
        return
    try:
        stored = {**(existing or {}), **data}
        if stored.get(match_scores.FIELD) is firestore.DELETE_FIELD:
            stored.pop(match_scores.FIELD, None)
        if (
            document_size.estimate_firestore_document_bytes(stored, path if isinstance(path, str) else None)
            > 900 * 1024
        ):
            _drop_match_scores(data, 'capacity_full')
            if existing is not None and match_scores.FIELD in existing:
                data[match_scores.FIELD] = firestore.DELETE_FIELD
    except Exception:
        _drop_match_scores(data)


def update_owner_recognition_diagnostics(
    uid: str,
    conversation_id: str,
    diagnostics: dict,
    *,
    firestore_client=None,
    live_producer: LiveProducer | None = None,
):
    """Metadata-only terminal flush, including generations that never produced an identity map."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)

    @firestore.transactional
    def persist(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists:
            return False
        current = snapshot.to_dict() or {}
        if not permits_flush(client, transaction, uid, conversation_id, current, live_producer):
            return False
        if any(current.get(k) for k in ('deleted', 'is_locked')):
            return False
        patch = {owner_diagnostics.FIELD: diagnostics}
        _merge_owner_diagnostics(patch, current, ref.path)
        if patch and patch.get(owner_diagnostics.FIELD) != current.get(owner_diagnostics.FIELD):
            transaction.update(ref, patch)
        return True

    return run_transactional(client, persist)


def _first_week_created_epoch(data: Mapping[str, Any]) -> Optional[float]:
    value = data.get('created_at') or data.get('started_at')
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).timestamp()
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _first_week_for_write(
    data: Dict[str, Any], uid: str, conversation_state: Optional[Mapping[str, Any]] = None
) -> Optional[dict]:
    """Resolve the cached paid-start window for writes that can stamp a first-summary obligation."""
    if 'first_week_summary' in data or not isinstance(data.get('structured'), dict):
        return None
    if data.get('processing_tier') == 'historical' or (
        conversation_state is not None and conversation_state.get('processing_tier') == 'historical'
    ):
        return None
    if not first_week_enabled():
        return None
    if conversation_state is not None:
        existing_stamp = conversation_state.get('first_week_summary')
        if isinstance(existing_stamp, dict):
            return dict(existing_stamp)
        created_from = conversation_state
    else:
        created_from = data
    created_at = _first_week_created_epoch(created_from)
    if created_at is None:
        return None
    # A qualifying paid start cannot be later than the conversation's creation.
    # Once even that latest possible window has closed, skip the subscription read.
    if not first_week_window_can_open(created_at, now=time()):
        return None
    stamp = users_db.first_week_stamp_for(uid, created_at)
    if stamp and not first_week_open({'first_week_summary': stamp}, now=time()):
        return None
    return stamp


def _prepare_conversation_for_write(
    data: Dict[str, Any],
    uid: str,
    level: str,
    *,
    writer: str = 'prepare',
    preserve_transcript_identity: bool = False,
    conversation_id: Optional[str] = None,
    conversation_state: Optional[Mapping[str, Any]] = None,
    allow_offload: bool = True,
    home_list_context: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    transcript_pointer.require_own_reference(
        uid, conversation_id if conversation_id is not None else data.get('id'), data, writer
    )
    data = copy.deepcopy(data)
    data.pop(home_visibility_index.FIELD, None)
    data.pop('transcription_admission', None)  # Current authenticated read evidence, never persisted.
    carried_first_week_stamp = isinstance(data.get('first_week_summary'), Mapping) or (
        conversation_state is not None and isinstance(conversation_state.get('first_week_summary'), Mapping)
    )
    list_transcript.clear_derived(data, conversation_state)

    # Partial writes cannot certify an entire legacy row. Explicit prepare
    # reconciles them; full creates/processing results get compact content now.
    if isinstance(data.get('structured'), dict) and ('started_at' in data or 'recorded_start' in data):
        data.update(stamp_home_display(uid, data, 'conversation'))
    stamp_scope_index(data)
    conversation_recorded_time.stamp_for_write(data)
    first_week = _first_week_for_write(data, uid, conversation_state)
    if conversation_state is not None:
        stored_stamp = conversation_state.get('first_week_summary')
        if isinstance(stored_stamp, Mapping):
            data['first_week_summary'] = copy.deepcopy(dict(stored_stamp))
        for field in ('first_week_outcome', 'first_week_outcome_at'):
            stored_value = conversation_state.get(field)
            if stored_value is not None:
                data[field] = stored_value
            elif carried_first_week_stamp:
                # Close-out owns these fields. A stale processing snapshot with
                # null cannot clear a result committed after that snapshot.
                data.pop(field, None)
        if 'created_at' not in data and 'created_at' in conversation_state:
            data['created_at'] = conversation_state['created_at']
    if isinstance(data.get('first_week_summary'), Mapping):
        if not carried_first_week_stamp:
            data.setdefault('first_week_outcome', None)
        else:
            if data.get('first_week_outcome') is None:
                data.pop('first_week_outcome', None)
            if data.get('first_week_outcome_at') is None:
                data.pop('first_week_outcome_at', None)
    summary_delivery.prepare(data, uid, first_week=first_week)
    if owner_diagnostics.FIELD in data:
        try:
            value = owner_diagnostics.normalize(data[owner_diagnostics.FIELD])
        except Exception:
            value = {}
            record_fallback(
                component='other', from_mode='none', to_mode='none', reason='other', outcome='degraded', log=logger
            )
        if value:
            data[owner_diagnostics.FIELD] = value
        else:
            data.pop(owner_diagnostics.FIELD, None)
    if level not in {'standard', 'enhanced'}:
        data.pop('record_lane_owner', None)
    segments = data.get('transcript_segments')
    if not data.get('discarded') and isinstance(data.get('structured'), dict) and isinstance(segments, list):
        data['content_word_units'] = content_units(segments)
    if isinstance(segments, list) and any('original_text' in segment for segment in segments):
        from utils.agent_capabilities.transcripts import originals

        segments = data['transcript_segments'] = originals(segments)
    try:
        _reveal_match_scores_for_read(data, uid)
        if isinstance(segments, list):
            updates = match_scores.from_segments(segments)
            if updates:
                data[match_scores.FIELD] = match_scores.merge(data.get(match_scores.FIELD), updates)
    except Exception:
        # Optional metadata must never block content when decoding/merging fails.
        _drop_match_scores(data)
    if isinstance(segments, list):
        for segment in segments:
            segment.pop(match_scores.FIELD, None)
    if 'transcript_segments' in data and isinstance(data['transcript_segments'], list):
        if not preserve_transcript_identity:
            data['transcript_segments'] = canonicalize_transcript_segments_for_storage(data['transcript_segments'])
        from utils.conversations.speaker_grouping_storage import protect_segments

        compact = list_transcript.prepare(uid, data, conversation_state, home_list_context)
        data['transcript_segments'] = transcript_pointer.offload_or_inline(
            uid,
            conversation_id or data.get('id'),
            data['transcript_segments'],
            lambda value: _protect_json_value(value, uid, level),
            prepare_segments=lambda value: protect_segments(value, uid),
            conversation_state=data if allow_offload else {},
            current_state=conversation_state if allow_offload else None,
        )
        data['transcript_segments_compressed'] = True
        if compact is not None and not isinstance(data['transcript_segments'], dict):
            data[list_transcript.FIELD] = compact
    if match_scores.FIELD in data:
        try:
            encoded, trimmed = match_scores.encode_bounded(
                data[match_scores.FIELD], lambda rows: _protect_json_value(rows, uid, level)
            )
            if encoded is not None:
                data[match_scores.FIELD] = encoded
                if trimmed:
                    match_scores.record_failure(logger, trimmed=True, reason='capacity_full')
            else:
                _drop_match_scores(data, 'capacity_full')
        except Exception:
            # Never fall back to plaintext for enhanced protection.
            _drop_match_scores(data)
    if 'manual_speaker_assignments' in data:
        if not isinstance(data['manual_speaker_assignments'], dict):
            raise ValueError('manual_speaker_assignments must be an object')
        receipt = data['manual_speaker_assignments']
        if receipt:
            data['manual_speaker_assignments'] = _protect_json_value(receipt, uid, level)
            data['manual_speaker_assignments_compressed'] = True
        else:
            data.pop('manual_speaker_assignments', None)
            data.pop('manual_speaker_assignments_compressed', None)
    if 'user_corrections' in data and isinstance(data['user_corrections'], list):
        data['user_corrections'] = _protect_json_value(data['user_corrections'], uid, level)
        data['user_corrections_compressed'] = True
    if OPEN_LOOP_EXTRACTIONS_FIELD in data:
        # Server-only derived content (quotes from the conversation), so it
        # rides the same compressed/encrypted-at-rest protection as the other
        # derived JSON blobs. An explicit null clears a prior value together
        # with its marker; merge=True would otherwise keep both.
        open_loops = data.get(OPEN_LOOP_EXTRACTIONS_FIELD)
        if open_loops:
            if not isinstance(open_loops, dict):
                raise ValueError('open_loop_extractions must be an object')
            data[OPEN_LOOP_EXTRACTIONS_FIELD] = _protect_json_value(open_loops, uid, level)
            data[OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD] = True
        else:
            data[OPEN_LOOP_EXTRACTIONS_FIELD] = None
            data[OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD] = None
    # Editing a published card can expand a compact inline transcript back past the document limit.
    # Use only the snapshot the edit already owns. No reformatting of pointers or multipart parents.
    if conversation_state and isinstance(segments, list) and conversation_state.get('v3_derived'):
        stored = conversation_state.get('transcript_segments')
        blob = data['transcript_segments']
        if (
            isinstance(stored, (str, bytes))
            and type(blob) is type(stored)
            and len(blob) > len(stored)
            and not conversation_state.get('transcript_parts_present')
            and conversation_state.get('visibility') not in ('public', 'shared')
            and data.get('visibility') not in ('public', 'shared')
            and conversation_headroom.needs_space({**conversation_state, **data}, None)
        ):
            smaller = compact_inline_transcript(uid, blob, level)
            if smaller is not None:
                data['transcript_segments'] = smaller
    guard_match_score_size(data)
    return data


def encode_conversation_for_write(
    uid: str,
    conversation_data: Dict[str, Any],
    level: str = 'standard',
    *,
    conversation_state: Optional[Mapping[str, Any]] = None,
    allow_offload: bool = True,
) -> Dict[str, Any]:
    """Encode a conversation exactly as the write path stores it.

    The seam exists for harnesses that seed Firestore directly: a hand-written
    document with a plain ``transcript_segments`` list is a state production
    never writes, and seeding one hides encoding-aware guard bugs.
    """
    return _prepare_conversation_for_write(
        conversation_data, uid, level, conversation_state=conversation_state, allow_offload=allow_offload
    )


def _offload_processing_transcript(uid: str, data: dict, current: Optional[Mapping[str, Any]] = None) -> None:
    """Called after lifecycle/privacy guards; replay uploads outside the txn."""
    if not transcript_pointer.conversation_allows_offload(
        data, current
    ) or not transcript_pointer.config.write_admitted(uid):
        return
    raw = data.get('transcript_segments')
    if raw is None or isinstance(raw, dict):
        return
    segments = decode_transcript_segments_blob(
        uid, raw, bool(data.get('transcript_segments_compressed')), require_decryption=True
    )
    data['transcript_segments'] = transcript_pointer.offload_or_inline(
        uid, data.get('id'), segments, lambda _: raw, conversation_state=data, current_state=current
    )


def _decode_transcript_segments_strict(
    uid: str, raw_segments: Any, compressed: bool, *, require_decryption: bool = False
) -> List[Any]:
    from utils.conversations.speaker_grouping_storage import reveal_segments

    segments = decode_transcript_segments_blob(uid, raw_segments, compressed, require_decryption=require_decryption)
    reveal_segments(segments, uid)
    return segments


def decode_transcript_segments_verified(uid: str, raw_segments: Any, compressed: bool) -> List[Any]:
    """Strict decode for callers outside this module: raises unless the blob decodes and decrypts."""
    return _decode_transcript_segments_strict(uid, raw_segments, compressed, require_decryption=True)


def end_record_repair(uid: str, row: Mapping[str, Any]) -> dict | None:
    """Return the marker repair, or None while a marked row lacks readable stored speech."""
    if not row.get(v3_policy.END_RECORD):
        return {}
    try:
        segments = decode_transcript_segments_blob(
            uid,
            row.get('transcript_segments') or [],
            bool(row.get('transcript_segments_compressed')),
            require_decryption=True,
        )
    except (
        TranscriptSegmentsDecodeError,
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
        transcript_pointer.MultipartTranscriptUnreadable,
        transcript_multipart.InvalidMultipartTranscript,
    ):
        return None
    return {v3_policy.END_RECORD: False} if content_units(segments) else None


def _decode_public_transcript_segments_bounded(
    uid: str,
    raw_segments: Any,
    *,
    compressed: bool,
    max_stored_bytes: int = _PUBLIC_TRANSCRIPT_MAX_STORED_BYTES,
    max_decoded_bytes: int = _PUBLIC_TRANSCRIPT_MAX_DECODED_BYTES,
    max_segments: int = _PUBLIC_TRANSCRIPT_MAX_SEGMENTS,
    max_segment_text_chars: int = _PUBLIC_TRANSCRIPT_MAX_SEGMENT_TEXT_CHARS,
    decompressor_factory: Callable[[], Any] = zlib.decompressobj,
    retain_anchors: bool = False,
) -> List[Dict[str, Any]]:
    """Decode only the bounded compressed transcript shape used by public chat."""

    def invalid() -> ValueError:
        return ValueError('invalid bounded public transcript')

    if (
        compressed is not True
        or max_stored_bytes <= 0
        or max_decoded_bytes <= 0
        or max_segments < 0
        or max_segment_text_chars < 0
    ):
        raise invalid()

    try:
        if isinstance(raw_segments, str):
            # Enhanced storage encrypts the hex-encoded compressed bytes. Check
            # the encoded representation before invoking the decryptor so a
            # malformed Firestore value cannot allocate without a fixed bound.
            max_encrypted_chars = (((max_stored_bytes * 2) + 28 + 2) // 3) * 4
            if not raw_segments.isascii() or len(raw_segments) > max_encrypted_chars:
                raise invalid()
            decrypted_hex = encryption.decrypt(raw_segments, uid)
            if len(decrypted_hex) > max_stored_bytes * 2 or len(decrypted_hex) % 2 != 0:
                raise invalid()
            compressed_bytes = bytes.fromhex(decrypted_hex)
        elif isinstance(raw_segments, (bytes, bytearray, memoryview)):
            if len(raw_segments) > max_stored_bytes:
                raise invalid()
            compressed_bytes = bytes(raw_segments)
        else:
            raise invalid()

        if len(compressed_bytes) > max_stored_bytes:
            raise invalid()

        decompressor = decompressor_factory()
        decoded = decompressor.decompress(compressed_bytes, max_decoded_bytes + 1)
        if (
            len(decoded) > max_decoded_bytes
            or decompressor.unconsumed_tail
            or not decompressor.eof
            or decompressor.unused_data
        ):
            raise invalid()

        parsed = json.loads(decoded.decode('utf-8'))
        if not isinstance(parsed, list) or len(parsed) > max_segments:
            raise invalid()

        safe_segments: List[Dict[str, Any]] = []
        for segment in parsed:
            if not isinstance(segment, Mapping):
                raise invalid()
            text = segment.get('text')
            if not isinstance(text, str) or len(text) > max_segment_text_chars:
                raise invalid()
            safe_segment: Dict[str, Any] = {'text': text}
            is_user = segment.get('is_user')
            if isinstance(is_user, bool):
                safe_segment['is_user'] = is_user
            speaker_id = segment.get('speaker_id')
            if isinstance(speaker_id, int) and not isinstance(speaker_id, bool):
                safe_segment['speaker_id'] = speaker_id
            if retain_anchors:
                for field in ('id', 'segment_id', 'speaker_id_scope'):
                    value = segment.get(field)
                    if value is not None:
                        if not isinstance(value, str) or len(value) > 256:
                            raise invalid()
                        safe_segment[field] = value
                for field in ('start', 'end'):
                    value = segment.get(field)
                    if value is not None:
                        if isinstance(value, bool) or not isinstance(value, (int, float)):
                            raise invalid()
                        safe_segment[field] = value
            safe_segments.append(safe_segment)
        return safe_segments
    except (json.JSONDecodeError, RecursionError, TypeError, UnicodeDecodeError, ValueError, zlib.error) as exc:
        if isinstance(exc, ValueError) and str(exc) == 'invalid bounded public transcript':
            raise
        raise invalid() from exc


def raw_conversation_has_content(uid: str, conversation: Dict[str, Any], *, log_decode_failure: bool = True) -> bool:
    """Decide whether an un-decoded Firestore snapshot holds user content.

    ``transcript_segments`` is written compressed (and encrypted for enhanced
    users), so an empty segment list is a non-empty blob on the raw document.
    Only the decoded value distinguishes an empty recording from a real one.
    Undecodable segments count as content: never delete data we cannot read.
    """
    raw_segments = conversation.get('transcript_segments')
    other_content = bool(conversation.get('has_content')) or bool(conversation.get('photos'))
    if not isinstance(raw_segments, dict) and other_content:
        return True
    if not raw_segments and not isinstance(raw_segments, dict):
        return False
    try:
        segments = _decode_transcript_segments_strict(
            uid, raw_segments, bool(conversation.get('transcript_segments_compressed'))
        )
    except (transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
        # Only the transcript signal disappeared. Photos and the durable
        # content marker still forbid empty-recording deletion.
        return other_content
    except (json.JSONDecodeError, TypeError, zlib.error, ValueError) as e:
        if log_decode_failure:
            logger.error(f'raw_conversation_has_content: undecodable segments, assuming content. {uid} {e}')
        return True
    return bool(segments) or other_content


def effective_user_title(user_title: Any) -> Optional[str]:
    """The user's title override, or ``None`` when there is none.

    A blank string is no override: applying it would erase the generated (or
    deterministic) title and render the row "Untitled". Readers and the
    processing persists that re-apply the override resolve ``user_title``
    through this one rule, so the stored ``structured.title`` shows. The
    user-facing title writes (PATCH, ``set_title``) are unchanged.
    """
    return user_title if isinstance(user_title, str) and user_title.strip() else None


def _reveal_user_corrections_for_read(data: Dict[str, Any], uid: str) -> None:
    if data.get('user_corrections_compressed'):
        data['user_corrections'] = _reveal_json_value(data.get('user_corrections'), uid, True)


def decode_open_loop_extractions(uid: str, raw: Any, compressed: bool) -> Optional[dict]:
    """Strict write-side round trip; unreadable retained content must abort the write."""
    if raw is None:
        return None
    value = _reveal_json_value(raw, uid, compressed)
    if not isinstance(value, dict):
        raise ValueError('open_loop_extractions must be an object')
    return value


def get_open_loop_extractions(uid: str, conversation_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Decode the server-only open-loop extractions from one raw conversation document.

    Server-only by construction: the field is outside the Conversation wire
    model, and this helper (not ``prepare_conversation_for_read``) is the only
    intended reader. An absent, cleared, or undecodable value is None; a later
    daily pass treats that as "no extractions", never as an error.
    """
    if not conversation_data:
        return None
    if not conversation_data.get(OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD):
        return None
    try:
        value = _reveal_json_value(conversation_data.get(OPEN_LOOP_EXTRACTIONS_FIELD), uid, True)
    except (ValueError, TypeError, json.JSONDecodeError, zlib.error):
        return None
    return value if isinstance(value, dict) else None


def prepare_conversation_for_read(
    conversation_data: Optional[Dict[str, Any]],
    uid: str,
    *,
    firestore_client: Any = None,
    read_budget: Optional[ListReadBudget] = None,
    defer_home_title: bool = False,
) -> Optional[Dict[str, Any]]:
    if not conversation_data:
        return None

    data = conversation_headroom.restore_metadata(conversation_data)
    data.pop('transcription_admission', None)  # Only the current job lookup can supply this wire field.
    # Separate encrypted card data must not leak into hydrated detail or be
    # replayed as stale projection metadata by a logical-state writer.
    for field in (*DISPLAY_FIELDS, list_transcript.FIELD, list_transcript.SOURCE_VERSION):
        data.pop(field, None)
    if isinstance(data.get('transcript_segments'), dict):
        try:
            with transcript_multipart.use_document_budget(read_budget):
                data['transcript_segments'] = decode_transcript_segments_blob(uid, data['transcript_segments'], True)
        except transcript_pointer.TranscriptBlobAbsent:
            return None
        except TranscriptSegmentsDecodeError:
            if current_portability_read() is not None:
                raise
            data['transcript_segments'] = []
    data.pop('action_item_refresh', None)  # Internal task identities and deletion fingerprints.
    data.pop('live_transcript_replay_receipt', None)
    _reveal_user_corrections_for_read(data, uid)
    if is_completed_rule_discard(data):
        data['discarded'] = True
    apply_user_title(data, effective_user_title(data.get('user_title')))
    level = data.get('data_protection_level')

    if encryption.uses_at_rest_encryption(level):
        budget_kwargs = {'read_budget': read_budget} if read_budget is not None else {}
        decrypted = _decrypt_conversation_data(data, uid, firestore_client=firestore_client, **budget_kwargs)
        if decrypted is None:
            return None
        projected = project_home(
            uid,
            conversation_recorded_time.hydrate(decrypted),
            firestore_client=firestore_client,
            read_budget=read_budget,
            defer_home_title=defer_home_title,
        )

        return SnapshotRow.projected(conversation_data, projected)

    # Handle standard level with potential compression
    if data.get('transcript_segments_compressed'):
        if 'transcript_segments' in data and isinstance(data['transcript_segments'], bytes):
            try:
                decompressed_json = zlib.decompress(data['transcript_segments']).decode('utf-8')
                segments = json.loads(decompressed_json)
                if not isinstance(segments, list) or any(not isinstance(segment, dict) for segment in segments):
                    raise ValueError('Compressed transcript did not decode to segment objects')
                data['transcript_segments'] = segments
            except (TypeError, ValueError, zlib.error):
                if current_portability_read() is not None:
                    raise
                logger.warning('Invalid compressed conversation transcript')
                # An unreadable transcript is unknown. In particular, the
                # correction overlay must never receive encoded bytes.
                data.pop('transcript_segments', None)
                data.pop('transcript_segments_compressed', None)

    if isinstance(segments := data.get('transcript_segments'), list):
        from utils.conversations.speaker_grouping_storage import reveal_segments

        reveal_segments(segments, uid)
        from database.recurring_voice_privacy import filter_segments

        filter_segments(uid, segments, firestore_client=firestore_client, read_budget=read_budget)
    _reveal_manual_speaker_assignments_for_read(data, uid)
    _reveal_match_scores_for_read(data, uid)

    projected = project_home(
        uid,
        conversation_recorded_time.hydrate(data),
        firestore_client=firestore_client,
        read_budget=read_budget,
        defer_home_title=defer_home_title,
    )
    return SnapshotRow.projected(conversation_data, projected)


def prepare_listed_conversation(data, uid, *, verify_source=False, **options) -> Optional[Dict[str, Any]]:
    """Leave a card with an unreadable part out of the page, as one whose transcript object is gone.

    It must not fail the other cards, nor look like a conversation without speech.
    """
    try:
        if verify_source:
            if (
                data.get('owner_uid', uid) != uid
                or data.get('sync_merged_into')
                or data.get('v3_claims_transferred_to')
                or data.get('_v3_unreadable')
                or data.get('_recovery_transcript_decoded') is False
            ):
                return None
            # Verify once before display fallbacks can substitute silence for an unreadable transcript.
            try:
                lines = decode_transcript_segments_blob(
                    uid,
                    data.get('transcript_segments'),
                    bool(data.get('transcript_segments_compressed')),
                    require_decryption=True,
                )
            except (
                TranscriptSegmentsDecodeError,
                transcript_pointer.TranscriptBlobAbsent,
                transcript_pointer.TranscriptShredded,
            ):
                return None
            if not all(isinstance(line, dict) for line in lines):
                return None
            data = SnapshotRow.projected(data, {**data, 'transcript_segments': lines})
        return prepare_conversation_for_read(data, uid, **options)
    except transcript_pointer.MultipartTranscriptUnreadable as error:
        transcript_omissions.record(error)
        record_fallback(
            component='firestore_read',
            from_mode='multipart_transcript',
            to_mode='row_omitted',
            reason='malformed',
            outcome='degraded',
            log=logger,
        )
        return None


def document_data_with_revision(document) -> Optional[Dict[str, Any]]:
    """Return Firestore document data with its canonical server revision."""
    data = document.to_dict()
    if data is None:
        return None
    revision = firestore_revision_datetime(getattr(document, 'update_time', None))
    if revision is not None:
        data['updated_at'] = revision
    return SnapshotRow(data, document) if getattr(document, 'create_time', None) else data


def prepare_photo_for_write(data: Dict[str, Any], uid: str, level: str) -> Dict[str, Any]:
    data = copy.deepcopy(data)
    data['data_protection_level'] = level
    if encryption.uses_at_rest_encryption(level) and 'base64' in data and isinstance(data['base64'], str):
        data['base64'] = encryption.encrypt(data['base64'], uid)
    return data


def prepare_photo_for_read(photo_data: Optional[Dict[str, Any]], uid: str) -> Optional[Dict[str, Any]]:
    if not photo_data:
        return None
    data = copy.deepcopy(photo_data)
    level = data.get('data_protection_level')
    if level == 'e2ee' and isinstance(data.get('base64'), str):
        data['base64'] = encryption.decrypt_legacy_plaintext(data['base64'], uid)
    elif level == 'enhanced' and 'base64' in data and isinstance(data['base64'], str):
        try:
            data['base64'] = encryption.decrypt(data['base64'], uid)
        except Exception:
            # If decryption fails, it might be already decrypted or not encrypted.
            # We can log this, but for now, we'll just pass.
            pass
        data['base64'] = verified_encrypted_read(photo_data['base64'], data['base64'])
    return data


@prepare_for_read(decrypt_func=prepare_photo_for_read)
def get_conversation_photos(
    uid: str,
    conversation_id: str,
    *,
    include_pixels: bool = True,
    limit: Optional[int] = None,
    firestore_client: Any = None,
):
    client = firestore_client if firestore_client is not None else db
    user_ref = client.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    photos_ref = conversation_ref.collection('photos')
    if not include_pixels:
        photos_ref = photos_ref.select(
            ['id', 'storage_id', 'content_type', 'description', 'created_at', 'discarded', 'data_protection_level']
        )
    if limit is not None:
        photos_ref = photos_ref.limit(limit)
    photos = [doc.to_dict() for doc in photos_ref.stream()]
    return photos


def export_deleted_ids(uid: str, ids: list[str]) -> set[str]:
    """Photo and frame children can outlive a missing conversation document."""
    if not ids:
        return set()
    check_portability_read()
    context = current_portability_read()
    if context is None:
        return conversation_markers.deleted_ids(uid, ids, client=db)

    try:
        return conversation_markers.deleted_ids(uid, ids, client=db, export_context=context, timeout_limit=5.0)
    except transcript_multipart.MultipartReadExpired as exc:
        raise conversation_markers.ConversationMarkersUnavailable('Export marker deadline expired') from exc


def iter_all_conversation_photos(uid: str):
    start_key = db.document(f'users/{uid}/conversations/ /photos/ ')
    end_key = db.document(f'users/{uid}/conversations//photos/')
    query = db.collection_group('photos').where(filter=FieldFilter('__name__', '>=', start_key))
    query = query.where(filter=FieldFilter('__name__', '<=', end_key))
    previous, deleted = None, False
    for doc in iter_portability_guarded(query.stream()):
        check_portability_read()
        # Path format: users/{uid}/conversations/{conversation_id}/photos/{photo_id}
        parts = doc.reference.path.split('/')
        if len(parts) >= 6 and parts[-2] == 'photos' and parts[-4] == 'conversations':
            conversation_id = parts[-3]
            if conversation_id != previous:
                deleted = bool(export_deleted_ids(uid, [conversation_id]))
                previous = conversation_id
            if deleted:
                continue
            yield conversation_id, prepare_photo_for_read(doc.to_dict(), uid) or doc.to_dict()


def _sync_conversation_search_index(uid: str, conversation_id: str) -> None:
    """Converge the Typesense projection after a durable write (fail-open).

    The import stays inside the hook on purpose: several test harnesses load
    this module against stubbed ``utils`` packages without a real
    ``utils.conversations`` path, and a module-top import of the projection
    breaks them (PR #12819 round one).
    """
    try:
        from utils.conversations.typesense_index import sync_conversation_index_after_write

        sync_conversation_index_after_write(uid, conversation_id)
    except Exception as exc:
        logger.warning(
            "conversation Typesense sync hook failed uid=%s conversation_id=%s: %s", uid, conversation_id, exc
        )


def sync_conversation_search_index_public(uid: str, conversation_id: str) -> None:
    """Public alias for the post-write Typesense projection convergence."""
    _sync_conversation_search_index(uid, conversation_id)


def _delete_conversation_search_index(uid: str, conversation_id: str) -> None:
    """Remove one conversation from Typesense after a durable delete (fail-open)."""
    try:
        from utils.conversations.typesense_index import delete_conversation_index_doc

        delete_conversation_index_doc(uid, conversation_id)
    except Exception as exc:
        logger.warning(
            "conversation Typesense delete hook failed uid=%s conversation_id=%s: %s", uid, conversation_id, exc
        )


# *****************************
# ********** CRUD *************
# *****************************


def _reapply_current_manual_assignments(uid: str, write_data: dict, existing: dict) -> None:
    """A processor owns content, never the receipt read in its commit transaction."""
    write_data.pop('manual_speaker_assignments', None)
    write_data.pop('manual_speaker_assignments_compressed', None)
    level = existing.get('data_protection_level') or write_data.get('data_protection_level') or 'standard'
    if OPEN_LOOP_EXTRACTIONS_FIELD in write_data and write_data.get('data_protection_level') != level:
        # Processing may have encoded fresh extractions before a protection
        # migration committed. Re-protect that output at the transaction's level.
        extracted = decode_open_loop_extractions(
            uid, write_data[OPEN_LOOP_EXTRACTIONS_FIELD], bool(write_data.get(OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD))
        )
        write_data.update(_prepare_conversation_for_write({OPEN_LOOP_EXTRACTIONS_FIELD: extracted}, uid, level))
        write_data['data_protection_level'] = level
    if 'transcript_segments' not in write_data:
        return
    # Any replacement must either certify the final segments or clear the
    # previous receipt. The commit hook binds only receipts in this write.
    write_data.pop(list_transcript.FIELD, None)
    write_data.pop(list_transcript.SOURCE_VERSION, None)
    if existing.get('has_transcript_corrections'):
        # A reprocessor owns generated output, not captured speech or its legacy
        # anchors. Keep the exact committed blob and encoding across snapshots.
        for hint in list_transcript.SYNC_HINT_FIELDS:
            write_data.pop(hint, None)
        for field in ('transcript_segments', 'transcript_segments_compressed', 'data_protection_level'):
            if field in existing:
                write_data[field] = existing[field]
        if isinstance(write_data.get('speaker_resolution'), dict):
            write_data['speaker_resolution']['owner_profile_compared'] = None
        return
    receipt = decode_manual_speaker_assignments(
        uid, existing.get('manual_speaker_assignments'), bool(existing.get('manual_speaker_assignments_compressed'))
    )
    segments = _decode_transcript_segments_strict(
        uid, write_data['transcript_segments'], bool(write_data.get('transcript_segments_compressed'))
    )
    payload = {
        'transcript_segments': apply_manual_assignments(segments, receipt),
        'manual_speaker_assignments': receipt,
    }
    if match_scores.FIELD in write_data:
        # A processing snapshot can predate a protection migration. Remove its
        # prepared blob first so a failed re-encode cannot retain old plaintext.
        snapshot_scores = write_data.pop(match_scores.FIELD)
        try:
            current_scores = (
                _reveal_json_value(existing[match_scores.FIELD], uid, True) if match_scores.FIELD in existing else []
            )
            payload[match_scores.FIELD] = match_scores.merge_processing(
                current_scores,
                _reveal_json_value(snapshot_scores, uid, True),
                replace_resolution=(write_data.get('speaker_resolution') or {}).get('status')
                in ('resolved', 'unavailable'),
            )
        except Exception:
            # Omitting this optional update leaves the current stored blob intact.
            match_scores.record_failure(logger, reason='malformed_doc')
    if owner_diagnostics.FIELD in write_data:
        payload[owner_diagnostics.FIELD] = write_data.pop(owner_diagnostics.FIELD)
        _merge_owner_diagnostics(payload, existing)
    write_data.update(
        _prepare_conversation_for_write(
            payload,
            uid,
            level,
            conversation_id=write_data.get('id'),
            allow_offload=False,
            home_list_context=write_data,
        )
    )
    write_data['data_protection_level'] = level


def _batch_identity_membership_current(uid, incoming, existing):
    from utils.conversations.speaker_resolution_inputs import transcript_membership

    resolution = incoming.get('speaker_resolution') or {}
    expected = resolution.get('input_membership_sha256')
    if not expected:
        return True
    current = _decode_transcript_segments_strict(
        uid,
        existing.get('transcript_segments', []),
        bool(existing.get('transcript_segments_compressed')),
        require_decryption=True,
    )
    return expected == transcript_membership(current)


def _stage_notes_identity(transaction, user_ref, write_data, existing, *, defer=False):
    identity = plan_notes_identity if defer else stage_notes_identity
    return identity(
        transaction,
        user_ref,
        write_data,
        existing,
        decode_segments=_decode_transcript_segments_strict,
        decode_receipt=decode_manual_speaker_assignments,
        encode=lambda data, owner, level: _prepare_conversation_for_write(
            data,
            owner,
            level,
            conversation_id=write_data.get('id'),
            allow_offload=False,
            conversation_state={**(existing or {}), **write_data},
            home_list_context=write_data,
        ),
    )


def _plan_multipart_processing(tx, user, ref, payload, existing):
    from database.recurring_voice_privacy import filter_processing_write

    _, people = _stage_notes_identity(tx, user, payload, existing, defer=True)
    if 'transcript_segments' not in payload:
        return people, None
    raw = payload['transcript_segments']
    if raw == existing.get('transcript_segments'):
        payload.pop('transcript_segments')
        payload.pop('transcript_segments_compressed', None)
        return people, None
    filter_processing_write(tx, user, payload)
    segments = _decode_transcript_segments_strict(
        user.id,
        payload['transcript_segments'],
        bool(payload.get('transcript_segments_compressed')),
        require_decryption=True,
    )
    if not segments:
        raise transcript_multipart.InvalidMultipartTranscript('processing cannot empty a multipart transcript')
    return people, transcript_part_retirement.plan_replacement(
        tx, ref, user.id, existing, segments, payload, firestore_client=db, preserve_unchanged=True
    )


def _stage_multipart_processing(tx, user, ref, plan):
    if plan is None:
        return
    people, replacement = plan
    stage_notes_people(tx, user, people)
    if replacement is not None:
        replacement.stage(tx, ref)


def is_soft_deleted(conversation: Optional[Mapping[str, Any]]) -> bool:
    """Whether a conversation is a soft-deleted tombstone.

    A tombstone is invisible to the user, so any content operation that reads it
    and writes derived state — merging its segments, or reprocessing to
    regenerate structured data, action items, memories and embeddings —
    resurrects data the user deleted. Such operations must reject a tombstone.

    Shared predicate behind that contract (sync #10119 via `eligible_merge_target`,
    merge #10262, reprocess, list/count/search after #15193 donor redirects).
    Deliberately distinct from `discarded`, which stays revivable: the merge and
    reprocess paths intentionally revive a discarded row. Redirect tombstones
    also stamp `discarded=True` so the indexed `discarded == False` filter hides
    them; `include_discarded=True` readers still consult this predicate.
    """
    return bool(conversation) and bool(conversation.get('deleted'))


@phase_shadow.compare('home_visibility')
def is_visible_conversation(
    conversation: Optional[Mapping[str, Any]],
    *,
    include_discarded: bool = False,
    presentation: bool = False,
    include_recordings: bool = False,
    hide_home: bool = False,
    capture_only: bool = False,
    show_held: bool = False,
) -> bool:
    """Whether a stored conversation may be put in front of a user or downstream job."""
    if not conversation:
        return False
    if is_pre_pairing_quarantined(conversation):
        return False
    if capture_only and conversation.get('v3_derived'):
        return False
    if (conversation.get('recording') and not include_recordings) or (hide_home and conversation.get('home_hidden')):
        return False
    if (
        is_soft_deleted(conversation)
        or getattr(conversation.get('status'), 'value', conversation.get('status')) == 'failed'
    ):
        return False
    if not include_discarded:
        # Dream duplicate captures are folded out of product reads, but the
        # preserved recordings stay visible to export/compliance readers.
        if (
            conversation.get('dream_duplicate_of')
            or bridge_pending.hidden(conversation)
            or (
                is_settling_fragment(conversation, show_held=show_held)
                and not (presentation and transcribing_hold.applies(conversation, stored=True))
            )
            or conversation.get('discarded')
            or is_completed_rule_discard(conversation)
        ):
            return False
    return True


# Rows the indexed query still matches but readers hide (completed rule
# discards, ``home_hidden`` v3 windows, recordings, tombstones, holds). Skip at
# most this many HIDDEN rows while filling one page; visible rows never count.
# One stale row must not empty the page, and a pile must not walk the
# collection. Measured 2026-11-18 over 648 v3-active owners: the longest
# hidden run is p99 93, max 158 rows. Past the cap the page may be short, but
# it still reports how many storage rows it consumed and that more remain, so
# pagination continues. 512 rows plus a page stays far inside the request's
# 25,000-document list budget, and list reads select no transcript blobs.
# Readers without a request budget (full-document internal callers) keep the
# old 64-row allowance, so their worst case does not grow.
_HIDDEN_ROW_PAGE_SKIP_CAP = 512
_UNBUDGETED_HIDDEN_ROW_SKIP_CAP = 64


def _conversation_list_cursor_enabled(uid: Optional[str]) -> bool:
    if uid is None:
        return False
    try:
        return lever_enabled('conversation_list_cursor', uid)
    except ValueError:
        # WQ4's new lever is registered by the integrator in a separate file.
        # Until then, the unknown-name guard must keep existing lists working.
        return False


def _with_conversation_cursor_envelope(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        uid = args[0] if args else kwargs.get('uid')
        if (
            not kwargs.get('page_envelope', False)
            or kwargs.get('metadata_only', False)
            or not _conversation_list_cursor_enabled(uid)
        ):
            return func(*args, **kwargs)
        page = {}
        kwargs['cursor_page'] = page
        # Wrap after existing decorators have decrypted/hydrated individual rows.
        rows = func(*args, **kwargs)
        return {'conversations': rows, 'next_cursor': page.get('next_cursor')}

    return wrapper


def _checked_list_rows(stream, uid, visible, include_snapshot_id, budget, needed, hidden_left=None):
    """Check candidates before publishing a checkpoint or advancing a visible offset."""
    stream = iter(stream)
    measured = isinstance(budget, ListReadBudget)
    while True:
        if measured:
            budget.begin_list_scan(perf_counter_ns())
        rows = []
        ids = []
        candidates = 0
        remaining = budget.remaining_seconds if budget is not None else 0
        if budget is not None and budget.large_conversation_page:
            # Avoid repeated half-page splits as a slow scan approaches its deadline.
            reserve = min(remaining / 2, conversation_markers.BATCH_READ_SECONDS)
        else:
            # Verify an early prefix before a slow stream can strand the whole page.
            reserve = remaining - min(2.0, remaining / 2)
        try:
            for _ in range(100 if uid is not None else 1):
                try:
                    doc = next(stream, None)
                except ListReadBudgetExhausted as exc:
                    if ids:
                        raise conversation_markers.ConversationMarkersUnavailable() from exc
                    raise
                if doc is None:
                    break
                row = _list_document_data(doc, include_snapshot_id)
                candidate = row is not None and visible(row)
                rows.append((doc, row, candidate))
                if candidate:
                    candidates += 1
                    ids.append(doc.id)
                    if row.get('id') and row['id'] != doc.id:
                        ids.append(row['id'])
                if candidates >= needed or len(rows) - candidates == hidden_left:
                    break
                if budget is not None and (
                    budget.remaining_documents < len(ids) + 2 or budget.remaining_seconds <= reserve
                ):
                    break
        finally:
            marker_started = perf_counter_ns() if measured else 0
            if measured:
                budget.end_list_scan(marker_started)
        if not rows:
            return
        blocked = set()
        if uid is not None:
            if measured and ids:
                budget.begin_list_markers(marker_started)
            try:
                blocked = conversation_markers.deleted_ids(uid, ids, client=db, budget=budget, timeout_limit=4.0)
            finally:
                if measured and ids:
                    budget.end_list_markers(perf_counter_ns())
        for doc, row, candidate in rows:
            allowed = candidate and doc.id not in blocked and row.get('id') not in blocked
            if allowed:
                needed -= 1
            elif hidden_left is not None:
                hidden_left -= 1
            yield doc, row, allowed


class _PageFill:
    """Fill one page of visible rows from a newest-first query.

    Hidden rows count against the cap (:data:`_HIDDEN_ROW_PAGE_SKIP_CAP` under a
    request budget); visible rows
    do not. A row for which ``consume`` returns False was left out and counts as hidden.
    ``consumed`` is the number of storage rows this page read past its
    start (the raw-offset advance), and ``has_more`` says whether the scan
    stopped before the end of the query. A budget cut keeps the honest prefix.

    A page that fills to ``limit`` reports ``has_more`` without probing for a
    next row, so a query that ends exactly on a page boundary costs the client
    one extra request that returns an empty page. That is intended: a probe
    would charge every full page one more read to save that rare request.
    """

    def __init__(
        self,
        conversations_ref,
        *,
        limit,
        budget,
        visible,
        uid=None,
        scout=None,
        consume=None,
        scan=None,
        include_snapshot_id=False,
    ):
        self.conversations_ref = conversations_ref
        self.limit = limit
        self.budget = budget
        self.visible = visible
        self.uid = uid
        self.consume = consume
        self.include_snapshot_id = include_snapshot_id
        # Lean refills (see :class:`_Scout`); None keeps full-document refills.
        self.scout = scout if scout is not None and hasattr(conversations_ref, 'select') else None
        # Hidden rows of the first, full window that the scout's flags alone would have caught.
        self.scout_hits = 0
        self.hydrated = 0
        self.rows: List[Dict[str, Any]] = []
        self.last_doc = None
        self.consumed = 0
        # ``scan(doc)`` of every consumed row, in order, when a list bookmark records them.
        self._scan = scan
        self._trail: List[Any] = []
        self.skipped = 0
        self.has_more = False
        self._unconsumed_row_pending = False
        self.cap = _HIDDEN_ROW_PAGE_SKIP_CAP if budget is not None else _UNBUDGETED_HIDDEN_ROW_SKIP_CAP
        # A released large-page indexer cannot advance past a short page. Allow one
        # more hidden window under the same document and wall deadlines, since a
        # same-offset retry would otherwise hit exactly the same stopping point.
        if budget is not None and budget.require_full_conversation_page:
            self.cap *= 2

    def scanned(self) -> List[Any]:
        """``scan`` of the storage rows this page consumed, in query order; rewound rows are trimmed."""
        return self._trail[: self.consumed]

    def _advance(self, doc) -> None:
        self.consumed += 1
        self.last_doc = doc
        if self._scan is not None:
            self._trail.append(self._scan(doc))

    def run(self, query, batch_limit, *, transaction=None):
        """``transaction`` reads only the first window (a read-only snapshot); refills read live."""
        try:
            self._run(query, batch_limit, transaction)
        except ListReadBudgetExhausted:
            # A fetched row whose preparation ran out of budget has not advanced
            # the checkpoint. Keep that row retryable even when it is the first
            # visible row; the next request gets a fresh budget.
            self.has_more = self.consumed > 0 or self._unconsumed_row_pending
        return self

    def _run(self, query, batch_limit, transaction=None):
        refill = 0
        while True:
            fetched = 0
            stream = budgeted_stream_iter(query, self.budget, transaction=transaction)
            transaction = None
            for doc, conversation, visible in _checked_list_rows(
                stream,
                self.uid,
                self.visible,
                self.include_snapshot_id,
                self.budget,
                self.limit - len(self.rows),
                self.cap - self.skipped,
            ):
                fetched += 1
                if self.consume is not None:
                    try:
                        self.budget.check()
                        if visible:
                            visible = self.consume(conversation, doc, self.consumed + 1, self.skipped) is not False
                    except ListReadBudgetExhausted:
                        self._unconsumed_row_pending = True
                        raise
                self._advance(doc)
                if not visible:
                    self.skipped += 1
                    if self.scout is not None and conversation is not None and self.scout.hidden(conversation):
                        self.scout_hits += 1
                    if self.skipped >= self.cap:
                        self.has_more = True
                        return
                    continue
                self.rows.append(conversation)
                if len(self.rows) >= self.limit:
                    self.has_more = True
                    return
            if fetched < batch_limit or self.last_doc is None:
                return
            if not hasattr(self.conversations_ref, 'start_after'):
                # Fakes without bookmarks cannot refill; a full window may have more.
                self.has_more = True
                return
            # Refill only missing slots at first, then double through a hidden
            # run so a long run costs a few RPCs, never one RPC per row.
            missing = self.limit - len(self.rows)
            refill += 1
            batch_limit = min(
                missing + self.cap - self.skipped,
                missing if refill == 1 else max(missing, 2 * batch_limit),
            )
            # Refill lean only where the scout's flags explain most of what this page hid so far
            # (recordings, hidden windows, tombstones). A run hidden for reasons only the full
            # predicate sees would make every row a candidate and pay a second read for each.
            if self.scout is not None and self.scout_hits * 2 >= self.skipped:
                self._run_lean(batch_limit)
                return
            query = self.conversations_ref.start_after(self.last_doc).limit(batch_limit)

    def _run_lean(self, batch_limit):
        """Refill through a hidden run without downloading the hidden rows.

        A refill only happens once a page met hidden rows. From there each batch
        streams a few visibility fields per row, and only rows that may be
        visible are then read in full and put through the complete predicate.
        Every scanned row still counts as one read, but a hidden recording no
        longer ships its document body to be thrown away.

        Candidates not yet read in full are never counted as consumed: a budget
        cut rewinds to just before the first of them, so the next request starts
        there and no visible row is skipped.
        """
        scout_ref = self.conversations_ref.select(self.scout.fields)
        while True:
            fetched = 0
            pending: List[Any] = []
            rewind = None
            stop = False
            if isinstance(self.budget, ListReadBudget):
                self.budget.begin_list_scan(perf_counter_ns())
            try:
                for doc in budgeted_stream_iter(scout_ref.start_after(self.last_doc).limit(batch_limit), self.budget):
                    fetched += 1
                    hidden = self.scout.hidden(doc.to_dict() or {})
                    if self.consume is not None:
                        self.budget.check()
                    if hidden:
                        self._advance(doc)
                        self.skipped += 1
                        if self.skipped >= self.cap:
                            stop = True
                            break
                        continue
                    if rewind is None:
                        rewind = (self.consumed, self.last_doc)
                    pending.append((doc, self.consumed, self.last_doc))
                    self._advance(doc)
                    if len(self.rows) + len(pending) >= self.limit:
                        stop = True
                        break
            except ListReadBudgetExhausted:
                if rewind is not None:
                    self.consumed, self.last_doc = rewind
                raise
            finally:
                if isinstance(self.budget, ListReadBudget):
                    self.budget.end_list_scan(perf_counter_ns())
            self._hydrate(pending)
            if len(self.rows) >= self.limit or self.skipped >= self.cap:
                # A full page, or the hidden-row cap: more may follow.
                self.has_more = True
                return
            if not stop and fetched < batch_limit:
                return
            missing = self.limit - len(self.rows)
            batch_limit = min(missing + self.cap - self.skipped, max(missing, 2 * batch_limit))

    def _hydrate(self, pending):
        if not pending:
            return
        try:
            snapshots = {
                snapshot.id: snapshot
                for snapshot in budgeted_get_all(
                    db, [doc.reference for doc, _, _ in pending], self.budget, field_paths=self.scout.hydrate_fields
                )
            }
        except ListReadBudgetExhausted:
            _, self.consumed, self.last_doc = pending[0]
            raise
        self.hydrated += len(pending)
        checked = {
            snapshot.id: (row, allowed)
            for snapshot, row, allowed in _checked_list_rows(
                snapshots.values(), self.uid, self.visible, self.include_snapshot_id, self.budget, len(pending)
            )
        }
        for doc, preceding_count, preceding_doc in pending:
            try:
                if self.consume is not None:
                    self.budget.check()
                conversation, visible = checked.get(doc.id, (None, False))
                if self.consume is not None:
                    self.budget.check()
                    if visible:
                        visible = self.consume(conversation, doc, preceding_count + 1, self.skipped) is not False
            except ListReadBudgetExhausted:
                self.consumed, self.last_doc = preceding_count, preceding_doc
                raise
            if not visible:
                self.skipped += 1
                continue
            self.rows.append(conversation)


def _list_document_data(snapshot, include_snapshot_id):
    data = document_data_with_revision(snapshot)
    if data is not None and include_snapshot_id:
        data['_home_list_snapshot_id'] = snapshot.id
    return data


def _visibility(**options):
    return lambda conversation: is_visible_conversation(conversation, **options)


class _Scout:
    """The cheap first look a lean refill takes at a row.

    ``hidden`` mirrors the leading clauses of :func:`is_visible_conversation`
    that need only stored flags: raw recordings, ``home_hidden`` v3 windows and
    tombstones. Measured 2026-11-24 on a v3 owner, those were 3,016 of the newest
    4,000 rows the Home query matched. It may only ever say hidden for a row the
    full predicate also hides; every other row is read in full and judged there.
    """

    def __init__(self, *, sort_field, include_recordings, hide_home, hydrate_fields=None):
        self.fields = sorted(
            {sort_field, 'recording', 'home_hidden', 'home_hidden_reason', 'pre_pairing_quarantined', 'deleted'}
        )
        self.include_recordings = include_recordings
        self.hide_home = hide_home
        self.hydrate_fields = hydrate_fields

    def hidden(self, row: Mapping[str, Any]) -> bool:
        return bool(
            is_pre_pairing_quarantined(row)
            or (row.get('recording') and not self.include_recordings)
            or (self.hide_home and row.get('home_hidden'))
            or row.get('deleted')
        )


def _lean_skip_enabled() -> bool:
    """Kill switch for lean hidden-run refills: on unless set off."""
    return os.getenv('OMI_LIST_LEAN_SKIP_ENABLED', 'true').strip().lower() not in {'0', 'false', 'off', 'no'}


def _collect_cursor_conversation_page(
    conversations_ref,
    *,
    limit,
    include_discarded,
    budget,
    bookmark,
    uid=None,
    presentation=False,
    include_recordings=False,
    hide_home=False,
    capture_only=False,
    show_held=False,
    report=None,
    scout=None,
    consume=None,
    include_snapshot_id=False,
):
    """Bound the scan by page size plus the hidden-row allowance.

    ``report`` (when given) receives ``storage_rows`` and ``has_more``.
    """
    fill = _PageFill(
        conversations_ref,
        limit=limit,
        budget=budget,
        uid=uid,
        visible=_visibility(
            include_discarded=include_discarded,
            presentation=presentation,
            include_recordings=include_recordings,
            hide_home=hide_home,
            capture_only=capture_only,
            show_held=show_held,
        ),
        scout=scout,
        consume=consume,
        include_snapshot_id=include_snapshot_id,
    ).run(conversations_ref.start_after(bookmark).limit(limit), limit)
    if report is not None:
        report.update(storage_rows=fill.consumed, has_more=fill.has_more, hidden_rows=fill.skipped)
    return fill.rows, fill.last_doc


def _collect_visible_conversation_page(
    conversations_ref: Any,
    *,
    limit: int,
    offset: int,
    include_discarded: bool,
    budget: Optional[ListReadBudget] = None,
    uid: Optional[str] = None,
    cursor: Optional[str] = None,
    cursor_page: Optional[Dict[str, Any]] = None,
    cursor_filters: Optional[Dict[str, Any]] = None,
    sort_field: str = 'created_at',
    presentation: bool = False,
    include_recordings: bool = False,
    hide_home: bool = False,
    capture_only: bool = False,
    show_held: bool = False,
    hydrate_fields: Optional[List[str]] = None,
    indexed_home: bool = False,
    on_prepared=None,
    strict_cursor: bool = False,
    first_page_ref: Any = None,
    list_route: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Page visible rows.

    ``include_discarded=True`` scans and fills, because donor tombstones are not
    excluded by an indexed flag; its ``offset`` counts visible rows.
    ``include_discarded=False`` keeps the indexed ``discarded == False`` query's
    server ``limit``/``offset`` (desktop parity), so its ``offset`` counts
    storage rows. If that window is full but some rows are hidden, keep reading
    after the last snapshot until the page is full or the hidden-row cap hits.

    ``cursor_page`` (when given) receives ``storage_rows``, the amount the
    caller's next ``offset`` must advance by, and ``has_more``, whether the scan
    stopped before the end of the query. A short page is not the end: a long
    hidden run can cut a page short while more visible rows remain behind it.
    With the cursor lever on it also receives ``next_cursor``.

    ``strict_cursor`` raises :class:`HomeCursorInvalid` for a cursor this scope did not issue,
    and ``first_page_ref`` (a positioned query) replaces the offset query for a cursorless page.

    ``list_route`` names an offset list route eligible for count-verified bookmarks
    (:mod:`database.conversation_list_bookmarks`); other callers keep the plain offset query.
    """
    cursor_enabled = indexed_home or strict_cursor or _conversation_list_cursor_enabled(uid)
    scope = None
    if cursor_enabled:
        filters = dict(uid=uid, sort_field=sort_field, include_discarded=include_discarded, **(cursor_filters or {}))
        if indexed_home:
            filters[home_visibility_index.FIELD] = True
        scope = query_scope(filters)
    visible = _visibility(
        include_discarded=include_discarded,
        presentation=presentation,
        include_recordings=include_recordings,
        hide_home=hide_home,
        capture_only=capture_only,
        show_held=show_held,
    )

    # Only budgeted list routes refill lean; internal full-document callers keep their reads.
    scout = (
        _Scout(
            sort_field=sort_field,
            include_recordings=include_recordings,
            hide_home=hide_home,
            hydrate_fields=hydrate_fields,
        )
        if budget is not None and not include_discarded and _lean_skip_enabled()
        else None
    )

    def finish(rows, last_doc, *, storage_rows, has_more, hidden_rows=0):
        if cursor_page is not None:
            cursor_page['storage_rows'] = storage_rows
            cursor_page['has_more'] = has_more
            cursor_page['hidden_rows'] = hidden_rows
        if cursor_enabled and cursor_page is not None:
            cursor_page['next_cursor'] = None
            if last_doc is not None:
                try:
                    cursor_page['next_cursor'] = encode_cursor(last_doc.to_dict().get(sort_field), last_doc.id, scope)
                except (ValueError, TypeError, AttributeError):
                    # A null/corrupt ordering key must omit the cursor, not 500 the list route.
                    logger.warning('conversation_list_cursor: ordering key unavailable; next cursor omitted')
        return rows

    def consume(row, doc, storage_rows, hidden_rows):
        budget.check()
        try:
            # The projected reader checks compact evidence before preparation.
            prepared = row if hydrate_fields is not None else prepare_listed_conversation(row, uid, read_budget=budget)
        except ListReadBudgetExhausted as error:
            budget.mark_exhausted(error.reason)
            raise
        budget.check()
        checkpoint = dict(storage_rows=storage_rows, has_more=True, hidden_rows=hidden_rows)
        if cursor_enabled:
            try:
                checkpoint['next_cursor'] = encode_cursor(row.get(sort_field), doc.id, scope)
            except (ValueError, TypeError, AttributeError):
                pass
        on_prepared(prepared, checkpoint)
        return prepared is not None  # The page is filled past a card that was left out.

    consume_row = consume if on_prepared is not None else None

    if cursor_enabled and cursor is not None:
        try:
            stamp, doc_id = decode_cursor(cursor, scope)
        except ValueError:
            if strict_cursor:
                raise HomeCursorInvalid('cursor was not issued for this Home branch')
            record_fallback(
                component='firestore_read',
                from_mode='cursor',
                to_mode='offset',
                reason='malformed',
                outcome='degraded',
                log=logger,
            )
        else:
            # Firestore implicitly orders document IDs in the last order's
            # direction. Make that tie-break explicit for the value cursor.
            ordered = conversations_ref.order_by('__name__', direction=firestore.Query.DESCENDING)
            report: Dict[str, Any] = {}
            rows, last_doc = _collect_cursor_conversation_page(
                ordered,
                report=report,
                uid=uid,
                limit=limit,
                include_discarded=include_discarded,
                budget=budget,
                presentation=presentation,
                include_recordings=include_recordings,
                hide_home=hide_home,
                capture_only=capture_only,
                show_held=show_held,
                bookmark=BookmarkDict({sort_field: stamp, '__name__': doc_id}),
                scout=scout,
                consume=consume_row,
                include_snapshot_id=hydrate_fields is not None,
            )
            return finish(rows, last_doc, **report)

    if include_discarded:
        skipped_visible = 0
        left_out = 0
        conversations: List[Dict[str, Any]] = []
        last_doc = None
        has_more = False
        unconsumed_row_pending = False
        try:
            stream = budgeted_stream_iter(conversations_ref, budget)
            for doc, conversation, is_visible in _checked_list_rows(
                stream, uid, visible, hydrate_fields is not None, budget, limit + offset
            ):
                try:
                    if consume_row is not None:
                        budget.check()
                    if not is_visible:
                        last_doc = doc
                        continue
                    if skipped_visible < offset:
                        skipped_visible += 1
                        last_doc = doc
                        continue
                    storage_rows = len(conversations) + left_out + 1
                    if consume_row is not None and not consume_row(conversation, doc, storage_rows, 0):
                        left_out += 1
                        last_doc = doc
                        continue
                    last_doc = doc
                    conversations.append(conversation)
                    if len(conversations) >= limit:
                        has_more = True
                        break
                except ListReadBudgetExhausted:
                    # Preparation can fail after the query yielded a row. Leave
                    # its checkpoint untouched so the caller can retry this
                    # page at the same visible offset.
                    unconsumed_row_pending = True
                    raise
        except ListReadBudgetExhausted:
            # If a row was fetched but not prepared, the same offset is retryable.
            # The client marks an empty truncated page as failed so load-more
            # waits for an explicit retry instead of requesting this offset in a loop.
            has_more = bool(conversations or left_out) or unconsumed_row_pending
        # This scan's offset counts visible rows, so the advance is the page size and the cards left out of it.
        return finish(conversations, last_doc, storage_rows=len(conversations) + left_out, has_more=has_more)

    def page_fill():
        scan = list_bookmarks.scan_row(sort_field) if bookmarks is not None else None
        return _PageFill(
            conversations_ref,
            limit=limit,
            budget=budget,
            visible=visible,
            uid=uid,
            scout=scout,
            consume=consume_row,
            scan=scan,
            include_snapshot_id=hydrate_fields is not None,
        )

    bookmarks = None
    if first_page_ref is not None:
        first_query = first_page_ref.limit(limit)
    else:
        if list_route is not None:
            bookmarks = list_bookmarks.plan_for(
                uid=uid,
                list_route=list_route,
                scope_fields=dict(
                    sort_field=sort_field,
                    include_discarded=include_discarded,
                    indexed_home=indexed_home,
                    presentation=presentation,
                    include_recordings=include_recordings,
                    hide_home=hide_home,
                    capture_only=capture_only,
                    show_held=show_held,
                    **(cursor_filters or {}),
                ),
            )
        if budget is not None and offset > 0:
            # Charged in full on every path, bookmark or not, so the fill sees the
            # same remaining allowance and truncates at the same row.
            try:
                budget.charge(offset)
            except ListReadBudgetExhausted:
                if bookmarks is not None:
                    bookmarks.outcome('budget_skip')
                # Nothing was read, so there is no position to resume from; a retry
                # would pay the same charge and stop here again.
                return finish([], None, storage_rows=0, has_more=False)
        first_query = conversations_ref.limit(limit).offset(offset)
    if bookmarks is None or offset <= 0:
        fill = page_fill().run(first_query, limit)
    else:
        fill = list_bookmarks.fill_offset_page(
            conversations_ref, page_fill, bookmarks, offset=offset, limit=limit, sort_field=sort_field, budget=budget
        )
    rows = finish(
        fill.rows, fill.last_doc, storage_rows=fill.consumed, has_more=fill.has_more, hidden_rows=fill.skipped
    )
    if bookmarks is not None:
        bookmarks.record(offset, fill.scanned(), fill.has_more)
    return rows


@set_data_protection_level(data_arg_name='conversation_data')
@prepare_for_write(
    data_arg_name='conversation_data',
    prepare_func=partial(_prepare_conversation_for_write, writer='upsert', allow_offload=False),
    preserve_refusal=True,
)
@after_write('conversations')
def upsert_conversation_with_lifecycle(uid: str, conversation_data: dict):
    from database.conversation_idle_policy import preserve_idle_processing_write
    from database.conversation_processing_result import privacy_neutral_update
    from database.recurring_voice_privacy import filter_processing_write

    # `updated_at` is Firestore document metadata exposed by reads, never an
    # application-owned field to replay into a later write.
    conversation_data.pop('updated_at', None)
    conversation_data.pop('audio_base64_url', None)
    conversation_data.pop('photos', None)

    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_data['id'])
    summary_tx = None
    summary_receipt = None
    delivery_outcome = None
    summary_changed = False
    fresh_recording = False
    ledger_stages: tuple[str, ...] = ()
    source_revision = 0
    settle_enabled = terminal_settled.serving(uid)

    @track_queue_transaction(firestore.transactional)
    def _write_processing_result(transaction):
        nonlocal summary_receipt, summary_changed, fresh_recording, delivery_outcome, ledger_stages, source_revision
        nonlocal summary_tx
        summary_tx = transaction
        summary_receipt = None
        delivery_outcome = None
        summary_changed = False
        fresh_recording = False
        ledger_stages = ()
        write_data = copy.deepcopy(conversation_data)
        idle_automatic = write_data.pop('_idle_automatic', False)
        write_data.pop('idle_backlog', None)
        write_data.pop('record_audio_partial', None)
        # Capture-group membership has one writer (database.capture_groups).
        write_data.pop(CAPTURE_GROUP_FIELD, None)
        existing_snapshot = conversation_ref.get(transaction=transaction)
        conversation_headroom.guard_owner(transaction, db, uid)
        source_revision = pipeline_ledger.source_revision(existing_snapshot)
        if getattr(existing_snapshot, 'exists', False):
            existing = existing_snapshot.to_dict() or {}
            if recording_writes.recording_refused(existing, 'upsert'):
                return False
            merge_job = write_data.get(conversation_merge_policy.TARGET_JOB)
            if merge_job is not None and existing.get(conversation_merge_policy.TARGET_JOB) != merge_job:
                raise conversation_merge_policy.MergeTargetTaken()
            if existing.get('deleted'):
                return
            if idle_automatic and not preserve_idle_processing_write(existing, write_data):
                return
            multipart = transcript_multipart.is_multipart(existing.get('transcript_segments'))
            if multipart and existing.get('is_locked'):
                raise transcript_multipart.InvalidMultipartTranscript('multipart processing target is locked')
            preserve_duplicate_hint(write_data, existing)
            if existing.get('arrival_at'):
                write_data['arrival_at'] = existing['arrival_at']
            if existing.get('record_lane_owner'):
                write_data['record_lane_owner'] = existing['record_lane_owner']
            else:
                write_data.pop('record_lane_owner', None)
            write_data.pop('record_seal_engine', None)  # Chosen once, at creation.
            # The partial coordinator alone owns this receipt, including its
            # internal barrier fields omitted by the public response model.
            if existing.get('record_audio_partial'):
                write_data['record_audio_partial'] = existing['record_audio_partial']
            else:
                write_data.pop('record_audio_partial', None)

            # Processing owns generated content, while these fields are explicitly
            # user-owned. The transaction retries if a concurrent mutation lands,
            # so an older in-memory Conversation cannot clobber that edit.
            # A null existing value means "never user-set" (stub docs dump None
            # fields), so only non-null values are preserved — otherwise the
            # stub's folder_id: None would revert every AI folder assignment.
            for field in (
                'starred',
                'folder_id',
                'visibility',
                'user_title',
                'user_corrections',
                'user_corrections_compressed',
                'user_overview',
            ):
                if existing.get(field) is not None:
                    write_data[field] = existing[field]

            # folder_id is user-owned even when explicitly cleared: the folder
            # move endpoints stamp folder_user_set, so "no folder" chosen by the
            # user (folder_id None + marker) must survive processing output.
            # Only a stub's never-user-touched None may be overwritten by the
            # AI folder assignment above.
            if existing.get('folder_user_set'):
                write_data['folder_id'] = existing.get('folder_id')

            user_title = effective_user_title(existing.get('user_title'))
            if user_title is not None:
                structured = write_data.get('structured')
                if not isinstance(structured, dict):
                    structured = {}
                    write_data['structured'] = structured
                structured['title'] = user_title
            if existing.get('user_overview'):
                write_data.setdefault('structured', {})['overview'] = existing['user_overview']

            _quality_processing_notes(uid, write_data, existing)
            _reapply_current_manual_assignments(uid, write_data, existing)
            plan = None
            if multipart:
                plan = _plan_multipart_processing(transaction, user_ref, conversation_ref, write_data, existing)
            else:
                _stage_notes_identity(transaction, user_ref, write_data, existing)
                filter_processing_write(transaction, user_ref, write_data)
            guard_match_score_size(write_data, existing, getattr(conversation_ref, 'path', None))
            if not multipart:
                _offload_processing_transcript(uid, write_data, existing)

            summary_receipt = summary_delivery.merge_result(existing, write_data, uid)
            stage_conversation_flow(transaction, existing, write_data)
            ledger_stages = pipeline_ledger.summary_stages(summary_receipt)
            recording_state.stage_summary(existing, write_data, ledger_stages)
            delivery_outcome = summary_terminal_outcome(existing, write_data)
            summary_changed = processing_backlog.stage_transition(
                transaction, uid, conversation_data['id'], existing, write_data, firestore_client=db
            )
            terminal_settled.stamp(existing, write_data, now=datetime.now(timezone.utc), enabled=settle_enabled)
            _stage_multipart_processing(transaction, user_ref, conversation_ref, plan)
            stamped = home_visibility_index.stamp(write_data, existing)
            if not multipart:
                conversation_headroom.make_space(transaction, conversation_ref, uid, existing, stamped)
            if masked_writes_enabled():
                # The row exists in this transaction's read; a masked update of
                # unchanged authority fields keeps the privacy token (SCA-3508).
                transaction.update(conversation_ref, privacy_neutral_update(stamped, existing))
            else:
                transaction.set(conversation_ref, stamped, merge=True)
            recording_facts.summary(transaction, user_ref, conversation_data['id'], ledger_stages, existing)
            return

        if idle_automatic:
            return
        write_data.setdefault('has_photos', False)
        _quality_processing_notes(uid, write_data, {})
        _stage_notes_identity(transaction, user_ref, write_data, {})
        filter_processing_write(transaction, user_ref, write_data)
        _offload_processing_transcript(uid, write_data)

        summary_receipt = summary_delivery.creation_result(write_data, uid)
        stage_conversation_flow(transaction, {}, write_data)
        ledger_stages = pipeline_ledger.summary_stages(summary_receipt)
        delivery_outcome = summary_terminal_outcome({}, write_data)
        summary_changed = processing_backlog.stage_transition(
            transaction, uid, conversation_data['id'], {}, write_data, firestore_client=db
        )
        terminal_settled.stamp({}, write_data, now=datetime.now(timezone.utc), enabled=settle_enabled)
        stamped = home_visibility_index.stamp(with_creation_scope_index(write_data))
        conversation_headroom.make_space(transaction, conversation_ref, uid, {}, stamped)
        transaction.set(conversation_ref, stamped)
        fresh_recording = stamped.get('status') == 'in_progress' and stamped.get('recording') is True
        recording_facts.summary(transaction, user_ref, conversation_data['id'], ledger_stages)

    if run_preloaded_transactional(db, _write_processing_result) is False:
        return False
    summary_delivery.report_go_commit(uid, conversation_data['id'], summary_receipt, summary_tx)
    if ledger_stages:
        # After the real commit, in the ledger's own fenced transaction.
        pipeline_ledger.record_summary(
            uid,
            conversation_data['id'],
            ledger_stages,
            revision=source_revision,
            source_ref=conversation_ref,
            owner_ref=user_ref,
            firestore_client=db,
        )
    if not fresh_recording:
        stop_quiet_check_for_conversation(uid, conversation_data['id'], firestore_client=db)
    summary_delivery.emit_result(uid, summary_changed, summary_receipt, delivery_outcome)
    if not fresh_recording:
        invalidate_people_stats_cache(uid)
        _sync_conversation_search_index(uid, conversation_data['id'])


def _quality_processing_notes(uid: str, data: dict, existing: Mapping[str, Any]) -> None:
    generated = data.get('structured')
    if not isinstance(generated, dict) or data.get('discarded'):
        return
    user_title = effective_user_title(existing.get('user_title'))
    prior = title_for_stability(existing)
    if user_title is None and not valid_title(prior) and notes_pending(generated):
        # A capture stub or raw completion has no notes to title. A fallback
        # title here would present the row as finished and keep the batch
        # projection from registering its first-summary obligation. A stored
        # stand-in (server minimum) stays; a stored placeholder is cleared.
        stored = existing.get('structured')
        stored_title = stored.get('title') if isinstance(stored, Mapping) else None
        # Same sanitization as generated notes (unsafe narration, quality flags). A
        # usable stand-in title keeps the policy from recording a title fallback
        # for a row that never had notes; the real title is set just below.
        cleaned = clean_structured({**generated, 'title': PENDING_TITLE_STAND_IN})
        cleaned['title'] = stored_title if valid_title(stored_title) else ''
    elif user_title is not None:
        cleaned = clean_structured(generated)
        cleaned['title'] = user_title
    else:
        cleaned = clean_structured(generated)
        units = data.get('content_word_units')
        if units is None:
            units = content_units(data.get('transcript_segments', []))
        # Recheck against the transaction's latest row. Generic stability would otherwise silently
        # restore the early outline title after the first notes selected a supported replacement.
        from utils.conversations.v3 import retitle

        if (
            existing.get('v3_derived') is True
            and existing.get('title_locked') is True
            and (
                not existing.get('v3_notes_written')
                or retitle.language_mismatch(existing, prior, cleaned.get('overview') or '')
            )
            and prior != cleaned['title']
            and retitle.contradicted(existing, prior, cleaned['title'], cleaned.get('overview'), units=units)
        ):
            reason = 'first_notes_correction'
        else:
            cleaned['title'], reason = stable_title(
                prior,
                cleaned['title'],
                previous_units=existing.get('title_content_units') or 0,
                current_units=units,
            )
        if units or existing.get('title_content_units'):
            data['title_content_units'] = title_basis(existing.get('title_content_units'), units, reason)
        if reason:
            data['title_change_reason'] = reason
            data['title_changed_at'] = datetime.now(timezone.utc)
    if existing.get('user_overview'):
        cleaned['overview'] = existing['user_overview']
        # Shared pages, link previews and exports show sections first, so new ones would hide the user's
        # words. A late rebuild already carries the stored notes whole.
        if not summary_delivery.late_rebuild(data.get('id')):
            cleaned['sections'] = []
    data['structured'] = cleaned
    # Every account: when a derived row first got a valid title, set once by the write that brings it.
    data.update(v3_metrics.first_title_stamp(existing, data, datetime.now(timezone.utc)))
    if data.get(NOTES_OUTPUT_HASH):
        document_path = '/'.join(('users', uid, 'conversations', str(data['id'])))
        parsed = parse_payload_strict(Structured, cleaned, document_path=document_path)
        data[NOTES_OUTPUT_HASH] = output_fingerprint(parsed)
    data.update(stamp_home_display(uid, {**existing, **data}, 'conversation'))


@set_data_protection_level(data_arg_name='conversation_data')
@prepare_for_write(
    data_arg_name='conversation_data',
    prepare_func=partial(_prepare_conversation_for_write, writer='processing', allow_offload=False),
    preserve_result=True,
)
@after_write('conversations')
def persist_processing_result_with_lifecycle(
    uid: str,
    conversation_data: dict,
    *,
    on_first_completion: Callable[[], None] | None = None,
    smart_merge_refresh: tuple[int, str] | None = None,
    expected_capture_group: tuple[str, int] | None = None,
    capture_group_notes_refresh: tuple[str, str] | None = None,
) -> bool:
    """Merge a processor result into its conversation.

    Deletion and stale sync transcript revisions are refused. With terminal-family
    serving, content merges without regressing completed status or superseding
    failure state. Only explicit user-restore authority permits failure to become
    success. Flag off retains the legacy lifecycle merge.

    ``on_first_completion`` runs after a successful commit that transitioned the
    existing row onto ``completed``. It must not raise; the persist outcome is
    independent of observers.
    """
    from database.conversation_idle_policy import preserve_idle_processing_write
    from database.conversations_v3_fence import permits, wake_repairs
    from database.conversation_processing_result import privacy_neutral_update, stamp_native_visibility
    from database.recurring_voice_privacy import filter_processing_write

    from utils.enrichment import tail_refresh

    tail_refresh.writing_summary()
    conversation_data.pop('updated_at', None)
    conversation_data.pop('audio_base64_url', None)
    conversation_data.pop('photos', None)

    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_data['id'])

    stale_sync_revision = False
    first_completed = False
    summary_tx = None
    summary_receipt = None
    delivery_outcome = None
    summary_changed = False
    notes_refresh_state_write = None
    terminal_refusal = None
    ledger_stages: tuple[str, ...] = ()
    source_revision = 0
    first_v3_summary = None
    family_enabled = terminal_settled.serving(uid)
    repairs = []

    @track_queue_transaction(firestore.transactional)
    def _persist(transaction) -> Literal['stored', 'quiet', 'fenced'] | conversations_v3_fence.PersistenceDecline:
        nonlocal stale_sync_revision, first_completed, summary_receipt, summary_changed, notes_refresh_state_write, delivery_outcome, terminal_refusal, ledger_stages, source_revision
        nonlocal first_v3_summary, summary_tx
        first_v3_summary = None
        repairs.clear()
        terminal_refusal = None
        summary_changed = False
        summary_tx = transaction
        summary_receipt = None
        delivery_outcome = None
        stale_sync_revision = False
        first_completed = False
        notes_refresh_state_write = None
        ledger_stages = ()
        write_data = copy.deepcopy(conversation_data)
        idle_automatic = write_data.pop('_idle_automatic', False)
        write_data.pop('idle_backlog', None)
        evidence_refresh = write_data.pop('_notes_evidence_reprocess', False)
        # Capture-group membership has one writer (database.capture_groups).
        write_data.pop(CAPTURE_GROUP_FIELD, None)
        # A result is a pre-pass snapshot; v3 writers, and creation for the seal engine, own these fields.
        for field in ('tile_state', 'v3_process_pending', 'summary_covers_through', 'record_seal_engine'):
            write_data.pop(field, None)
        existing_snapshot = conversation_ref.get(transaction=transaction)
        source_revision = pipeline_ledger.source_revision(existing_snapshot)

        def declined(reason: str, *, transient: bool = False):
            return conversations_v3_fence.PersistenceDecline(
                reason, getattr(existing_snapshot, 'update_time', None), transient
            )

        if not getattr(existing_snapshot, 'exists', False):
            # A processor is never an authority to recreate a conversation.
            # A late merge write could restore a deleted document and emit
            # derived side effects from it.
            return declined('missing')

        existing = existing_snapshot.to_dict() or {}
        if recording_writes.recording_refused(existing, 'processing'):
            if recording_writes.admission.get() == (uid, conversation_data['id']):
                raise recording_writes.SourceChanged
            claim = summary_delivery.PROCESS_CONTEXT.get()
            if claim and claim.get('claimed') and existing.get('summary_processing_owner') == claim['owner']:
                transaction.update(conversation_ref, {'summary_processing_lease_until': 0})
            return declined('recording')
        if idle_automatic and not preserve_idle_processing_write(existing, write_data):
            return declined('idle_policy_changed')
        if not python_owns_finalization(existing):
            return declined('foreign_owner')
        multipart = transcript_multipart.is_multipart(existing.get('transcript_segments'))
        if multipart and existing.get('is_locked'):
            return declined('locked', transient=True)
        handback = current_handback()
        if handback is not None or (not multipart and conversation_headroom.enabled()):
            marker = account_deletion_document(uid, firestore_client=db).get(transaction=transaction)
            if account_deletion_marker_blocks_access(
                marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
            ):
                return declined('deleted')
        # A delete writes this marker first and can stop before it flags the row.
        tombstone = user_ref.collection('deleted_conversations').document(conversation_data['id'])
        if tombstone.get(transaction=transaction).exists:
            return declined('deleted')
        if handback is not None:
            try:
                current = HandedBackNotes.from_row(uid, conversation_data['id'], existing)
            except NotesHandbackUnavailable:
                return declined('foreign_owner')
            if current != handback:
                return declined('processing_owner_changed', transient=True)
            write_data['go_finalization_custody'] = {'interrupted_notes_receipt': {'reconciled': True}}
        if existing.get('arrival_at'):
            write_data['arrival_at'] = existing['arrival_at']
        if expected_capture_group is not None:
            expected_group_id, expected_group_revision = expected_capture_group
            current_group = existing.get(CAPTURE_GROUP_FIELD) or {}
            if current_group.get('id') != expected_group_id or current_group.get('revision') != expected_group_revision:
                return declined('capture_group_changed')
        if capture_group_notes_refresh is not None:
            group_id, reservation_id = capture_group_notes_refresh
            if expected_capture_group is None or expected_capture_group[0] != group_id:
                return declined('capture_group_reservation')
            notes_refresh_state_write = capture_group_notes.read_success_write(
                transaction,
                uid,
                group_id,
                reservation_id,
                firestore_client=db,
            )
            if notes_refresh_state_write is None:
                return declined('capture_group_reservation')
        preserve_duplicate_hint(write_data, existing)
        if existing.get('record_lane_owner'):
            write_data['record_lane_owner'] = existing['record_lane_owner']
        if existing.get('record_audio_partial'):
            write_data['record_audio_partial'] = existing['record_audio_partial']
        else:
            write_data.pop('record_audio_partial', None)
        if existing.get('deleted'):
            return declined('deleted')
        if summary_delivery.repair_fenced(existing):
            repair = summary_delivery.REPAIR_CONTEXT.get() or {}
            if existing.get('sync_content_revision') != repair.get('summary_expected_revision'):
                return declined('repair_superseded')
            # Repair eligibility can change as another writer settles the row.
            return declined('repair_ineligible', transient=True)
        if summary_delivery.processing_fenced(existing):
            return declined('processing_owner_changed', transient=True)
        if evidence_refresh and effective_user_title(existing.get('user_title')):
            return declined('manual_title')
        if smart_merge_refresh is not None:
            expected_revision, expected_owner = smart_merge_refresh
            merge_state = existing.get('smart_merge') or {}
            lease = merge_state.get('refresh_lease') or {}
            until = lease.get('until')
            if (
                merge_state.get('revision') != expected_revision
                or lease.get('owner') != expected_owner
                or not isinstance(until, datetime)
                or until <= datetime.now(timezone.utc)
            ):
                return declined('smart_merge_refused', transient=True)
        sources = []
        if not permits(transaction, db, uid, conversation_data['id'], existing, repairs=repairs, sources=sources):
            return 'fenced'
        # A processor that read before another sync append cannot replace that
        # transcript or publish a summary derived from an obsolete revision.
        if existing.get('sync_content_revision') is not None and (
            write_data.get('sync_content_revision') != existing['sync_content_revision']
        ):
            stale_sync_revision = True
            return 'fenced'

        if not _batch_identity_membership_current(uid, write_data, existing):
            stale_sync_revision = True
            return declined('identity_membership_changed', transient=True)

        if write_data.get('discarded') is True and recovery_discard_payload(write_data):
            from utils.conversations.recovery import (
                RecoveryStructureUnavailableError,
                structured_has_protected_content,
            )

            try:
                _decode_transcript_segments_strict(
                    uid,
                    existing.get('transcript_segments', []),
                    bool(existing.get('transcript_segments_compressed')),
                    require_decryption=True,
                )
            except (TypeError, ValueError, zlib.error) as error:
                raise RecoveryStructureUnavailableError(
                    'server recovery discard requires a decoded transcript'
                ) from error
            # Admission and processing snapshots can precede a title edit or
            # restore. Refuse before writing any verdict/content: the existing
            # typed-minimum terminal path preserves a visible row and selfheal
            # reports dead_letter rather than a contradictory completed discard.
            if existing.get('sync_relevance_user_kept') or structured_has_protected_content(
                existing.get('structured'), existing.get('user_title')
            ):
                raise RecoveryStructureUnavailableError('server recovery discard lost to protected content')
        decision = write_data.get('relevance_decision')
        if isinstance(decision, dict) and decision.get('trigger') in {'server_recovery', 'silent_backfill'}:
            # Recovery enriches the durable capture; neither model normalization
            # nor a stale snapshot owns its encoding, audio, or speaker metadata.
            for field in (
                'transcript_segments',
                'transcript_segments_compressed',
                *list_transcript.SYNC_HINT_FIELDS,
                'data_protection_level',
                'audio_files',
                'speaker_resolution',
                match_scores.FIELD,
            ):
                write_data.pop(field, None)

        end_repair = {}
        if existing.get(v3_policy.END_RECORD) and write_data.get('status') == ConversationStatus.completed:
            end_repair = end_record_repair(uid, existing)
            if end_repair is None or (
                'transcript_segments' in write_data
                and end_record_repair(uid, {**existing, **write_data, v3_policy.END_RECORD: True}) is None
            ):
                return declined('summary_transcript_pending', transient=True)
            write_data.update(end_repair)

        # Restoring a legacy review row is an explicit user decision. A
        # processor that started before the restore may still carry the old
        # review/discarded verdict, so preserve the server-owned marker and
        # force the restored lifecycle state on every successful merge.
        if existing.get('sync_relevance_user_kept'):
            write_data['sync_relevance_user_kept'] = True
            write_data['discarded'] = False
            write_data['sync_relevance'] = 'keep'

        # Generated processing content never owns user-managed fields.
        # A null existing value means "never user-set" (stub docs dump None
        # fields), so only non-null values are preserved — otherwise the
        # stub's folder_id: None would revert every AI folder assignment.
        for field in (
            'starred',
            'folder_id',
            'visibility',
            'user_title',
            'user_corrections',
            'user_corrections_compressed',
            'user_overview',
        ):
            if existing.get(field) is not None:
                write_data[field] = existing[field]

        # folder_id is user-owned even when explicitly cleared: the folder
        # move endpoints stamp folder_user_set, so "no folder" chosen by the
        # user (folder_id None + marker) must survive processing output.
        # Only a stub's never-user-touched None may be overwritten by the
        # AI folder assignment above.
        if existing.get('folder_user_set'):
            write_data['folder_id'] = existing.get('folder_id')

        user_title = effective_user_title(existing.get('user_title'))
        if user_title is not None:
            structured = write_data.get('structured')
            if not isinstance(structured, dict):
                structured = {}
                write_data['structured'] = structured
            structured['title'] = user_title

        late = summary_delivery.late_rebuild(conversation_data['id'])
        if late and (rewritten := summary_delivery.unmarked_owner_overview(existing)):
            existing = {**existing, 'user_overview': rewritten}
            write_data['user_overview'] = rewritten
        if late and existing.get('user_overview') and isinstance(write_data.get('structured'), dict):
            # The owner's notes stay whole. Only a first task list may join them.
            items = write_data['structured'].get('action_items') or []
            write_data['structured'] = {**(existing.get('structured') or {}), 'action_items': items}
        if existing.get('user_overview'):
            write_data.setdefault('structured', {})['overview'] = existing['user_overview']

        if late.get('keep_tasks') and isinstance(write_data.get('structured'), dict):
            # The notes list the same tasks as before, because the rebuild makes no rows for new ones.
            write_data['structured']['action_items'] = (existing.get('structured') or {}).get('action_items') or []
        if late.get('quiet'):
            write_data['go_late_quiet'] = True  # Read by the summary-ready push.

        _quality_processing_notes(uid, write_data, existing)

        structured = write_data.get('structured')
        if existing.get('v3_rederive_live_run') and isinstance(structured, dict):
            # Late repair notes must retain the owner's current embedded state.
            stored = existing.get('structured')
            stored = stored if isinstance(stored, dict) else {}
            if existing.get(ACTION_ITEMS_EDIT_REVISION):
                structured['action_items'] = stored.get('action_items', [])
            if existing.get(EVENTS_EDIT_REVISION) or has_created_calendar_events(stored):
                structured['events'] = stored.get('events', [])

        _reapply_current_manual_assignments(uid, write_data, existing)
        plan = None
        if multipart:
            try:
                plan = _plan_multipart_processing(transaction, user_ref, conversation_ref, write_data, existing)
            except transcript_multipart.InvalidMultipartTranscript:
                return declined('multipart_transcript_unavailable', transient=True)
        else:
            _stage_notes_identity(transaction, user_ref, write_data, existing)
            filter_processing_write(transaction, user_ref, write_data)
        guard_match_score_size(write_data, existing, getattr(conversation_ref, 'path', None))

        if family_enabled:
            requested_status = write_data.get('status')
            # Processor snapshots never own the terminal classifier, even when
            # they were taken before another writer marked the row as failed.
            write_data.pop('terminal_family', None)
            write_data.pop('terminal_family_at', None)
            if requested_status == ConversationStatus.completed:
                write_data.pop('status', None)
                family = existing.get('terminal_family')
                dead_letter = existing.get('finalization_status') == 'dead_letter'
                # Restore authority is durable, and an explicit reprocess of a
                # hidden row commits it in this payload before the route's restore.
                user_restored = bool(existing.get('sync_relevance_user_kept')) or bool(
                    write_data.get('sync_relevance_user_kept')
                )
                failure_family = (
                    family if family in TERMINAL_FAILURE_FAMILIES else 'dead_letter' if dead_letter else None
                )
                if not failure_family and existing.get('status') == ConversationStatus.failed:
                    failure_family = 'failed'
                if failure_family and not user_restored:
                    terminal_refusal = (failure_family, 'terminal_failure')
                    # Keep the legacy marker too if a stale payload carries it.
                    write_data.pop('finalization_status', None)
                    write_data.pop('discarded', None)
                else:
                    if dead_letter:
                        # The restored generation supersedes the old failure;
                        # clear it atomically with the new success classifier.
                        write_data['finalization_status'] = None
                    updates = claim_conversation_status_in_txn(
                        existing | end_repair,
                        expected_status=existing.get('status'),
                        claimed_status=ConversationStatus.completed.value,
                        extra_updates=write_data,
                        allow_discarded=True,
                        terminal_family='success',
                        terminal_family_at=datetime.now(timezone.utc),
                    )
                    if updates is not None:
                        write_data.update(updates)
            elif 'status' in write_data and existing.get('status') == ConversationStatus.completed:
                # A deferred result may have started before enrichment finished.
                # It may refresh content, but cannot reopen the completed row.
                write_data.pop('status', None)
                family = existing.get('terminal_family')
                terminal_refusal = (
                    family if family in TERMINAL_FAILURE_FAMILIES else 'success',
                    'completed_status_regression',
                )

        else:
            _settle_discarded_finalization_projection(existing, write_data)

        if not multipart:
            _offload_processing_transcript(uid, write_data, existing)
        quiet = conversations_v3_fence.stage_quiet_notes(existing, write_data, sources)
        stamp_native_visibility(existing, write_data)
        # merge_result may restore a stored outline to an empty processing write.
        has_summary = write_data.get('summary_output_present')
        write_data.pop(tail_refresh.PENDING, None)
        if has_summary and existing.get(tail_refresh.PENDING):
            write_data[tail_refresh.PENDING] = None
        summary_receipt = summary_delivery.merge_result(existing, write_data, uid)
        stage_conversation_flow(transaction, existing, write_data)
        if has_summary and v3_metrics.first_summary_store(existing):
            write_data[v3_metrics.FIRST_SUMMARY_STORED_FIELD] = True
            first_v3_summary = existing
        ledger_stages = pipeline_ledger.summary_stages(summary_receipt)
        delivery_outcome = summary_terminal_outcome(existing, write_data)
        recording_state.stage_summary(existing, write_data, ledger_stages)
        summary_changed = processing_backlog.stage_transition(
            transaction, uid, conversation_data['id'], existing, write_data, firestore_client=db
        )
        # A created_at move can carry a row across an owner's Home index cutoff, so it restamps too.
        # Unchanged results write no bit (SCA-4102 F4).
        if any(flag in write_data for flag in home_visibility_index.FLAGS) or (
            'created_at' in write_data and write_data['created_at'] != existing.get('created_at')
        ):
            home_visibility_index.stamp(write_data, existing)
        _stage_multipart_processing(transaction, user_ref, conversation_ref, plan)
        # Processing never lists audio. Its snapshot may predate files that a save has listed since.
        if existing.get('audio_files'):
            write_data.pop('audio_files', None)
        if not multipart:
            conversation_headroom.make_space(transaction, conversation_ref, uid, existing, write_data)
        # Processing materializes the model's False default here too, or a snapshot from before a playable-audio save
        # set the flag. It never owns this one, so it neither adds a False nor replaces a True.
        if existing.get('private_cloud_sync_enabled') is not False and not write_data.get('private_cloud_sync_enabled'):
            write_data.pop('private_cloud_sync_enabled', None)
        if masked_writes_enabled() or family_enabled:
            # Processing materializes the model's False default. Preserve an
            # absent STT marker when that default carries no authority change.
            if 'uses_custom_stt' not in existing and write_data.get('uses_custom_stt') is False:
                write_data.pop('uses_custom_stt')
            # Existence was checked above in this transaction (SCA-3508 step a).
            transaction.update(conversation_ref, privacy_neutral_update(write_data, existing))
        else:
            transaction.set(conversation_ref, write_data, merge=True)
        recording_facts.summary(transaction, user_ref, conversation_data['id'], ledger_stages, existing)
        if notes_refresh_state_write is not None:
            state_document, state_update = notes_refresh_state_write
            transaction.set(state_document, state_update)
        existing_status = existing.get('status')
        write_status = write_data.get('status')
        first_completed = existing_status not in (
            ConversationStatus.completed,
            ConversationStatus.completed.value,
        ) and write_status in (ConversationStatus.completed, ConversationStatus.completed.value)
        return 'quiet' if quiet else 'stored'

    v3_processing = conversations_v3_fence.current() is not None
    try:
        with bump_conversation_epoch(uid, conversation_data.get('id'), writer=EpochWriter.FINALIZATION_JOB):
            if v3_processing:
                outcome = run_preloaded_transaction_with_contention_retry(db, _persist)
            else:
                outcome = run_preloaded_transactional(db, _persist)
    except (transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
        return False
    if repairs:
        wake_repairs(uid, repairs)
        return False
    if v3_processing:
        if outcome == 'fenced':
            raise conversations_v3_fence.ProcessingPersistenceFenced('v3_processing_not_completed')
        conversations_v3_fence.record_persistence_outcome(
            uid,
            conversation_data['id'],
            outcome if isinstance(outcome, conversations_v3_fence.PersistenceDecline) else None,
            quiet=outcome == 'quiet',
        )
    if isinstance(outcome, conversations_v3_fence.PersistenceDecline) and outcome.reason == 'recording':
        return False
    persisted = outcome in ('stored', 'quiet')
    if persisted:
        summary_delivery.report_go_commit(uid, conversation_data['id'], summary_receipt, summary_tx)
    if persisted and first_v3_summary is not None:
        v3_metrics.safe_metric(
            lambda: v3_metrics.observe_server_to_summary(first_v3_summary, datetime.now(timezone.utc))
        )
    if persisted and ledger_stages:
        # After the real commit, in the ledger's own fenced transaction.
        pipeline_ledger.record_summary(
            uid,
            conversation_data['id'],
            ledger_stages,
            revision=source_revision,
            source_ref=conversation_ref,
            owner_ref=user_ref,
            firestore_client=db,
        )
    if persisted and terminal_refusal is not None:
        _record_terminal_claim_refusal(*terminal_refusal)
    stop_quiet_check_for_conversation(uid, conversation_data['id'], firestore_client=db)
    summary_delivery.emit_result(uid, summary_changed, summary_receipt, delivery_outcome, persisted=persisted)
    if persisted:
        invalidate_people_stats_cache(uid)
    if persisted or stale_sync_revision:
        _sync_conversation_search_index(uid, conversation_data['id'])
    else:
        decline = outcome.reason if isinstance(outcome, conversations_v3_fence.PersistenceDecline) else None
        reason = decline if decline in ("missing", "deleted") else "unknown"
        delete_for(reason, _delete_conversation_search_index, uid, conversation_data['id'])
    if persisted and first_completed and on_first_completion is not None:
        try:
            on_first_completion()
        except Exception:
            pass
    return persisted


@set_data_protection_level(data_arg_name='conversation_data')
@prepare_for_write(
    data_arg_name='conversation_data',
    prepare_func=partial(_prepare_conversation_for_write, writer='create', allow_offload=False),
    preserve_result=True,
)
@after_write('conversations')
def create_conversation_if_absent_with_lifecycle(uid: str, conversation_data: dict) -> bool:
    """Atomically create a conversation document if it does not already exist."""
    conversation_data.pop('updated_at', None)
    if 'audio_base64_url' in conversation_data:
        del conversation_data['audio_base64_url']
    if 'photos' in conversation_data:
        del conversation_data['photos']
    conversation_data.setdefault('has_photos', False)

    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_data['id'])
    summary_receipt = summary_delivery.creation_result(conversation_data, uid)
    delivery_outcome = summary_terminal_outcome({}, conversation_data)
    terminal_settled.stamp({}, conversation_data, now=datetime.now(timezone.utc), enabled=terminal_settled.serving(uid))

    def stage_create(transaction, data):
        stage_conversation_flow(transaction, {}, data)
        if '_notes_identity' in data:
            _stage_notes_identity(transaction, user_ref, data, {})
        _offload_processing_transcript(uid, data)

    created, summary_changed = transcript_pointer.run_preloaded_operation(
        conversation_recorded_time.create_if_absent,
        uid,
        conversation_data,
        firestore_client=db,
        stage_identity=stage_create,
    )
    if not created:
        _sync_conversation_search_index(uid, conversation_data['id'])
        return False
    summary_delivery.emit_result(uid, summary_changed, summary_receipt, delivery_outcome)
    if not (conversation_data.get('status') == 'in_progress' and conversation_data.get('recording') is True):
        invalidate_people_stats_cache(uid)
        _sync_conversation_search_index(uid, conversation_data['id'])
    return True


def _mark_transcript_decode_status(uid: str, conversation_data: dict) -> None:
    """Verify the stored blob and pass decoded segments into normal hydration."""
    try:
        if 'transcript_segments' in conversation_data:
            conversation_data['transcript_segments'] = decode_transcript_segments_blob(
                uid,
                conversation_data['transcript_segments'],
                bool(conversation_data.get('transcript_segments_compressed')),
                require_decryption=True,
            )
        conversation_data['_recovery_transcript_decoded'] = True
    except (TypeError, ValueError, zlib.error):
        conversation_data['_recovery_transcript_decoded'] = False
        conversation_data['transcript_segments'] = []


@transcript_multipart.bounded_read_attempt
def get_conversation(
    uid,
    conversation_id,
    *,
    firestore_client: Any = None,
    read_site: FirestoreReadSite = FirestoreReadSite.UNATTRIBUTED,
    include_transcript_decode_status: bool | Callable[[dict], bool] = False,
    source_snapshot: 'firestore.DocumentSnapshot | None' = None,
    defer_home_title: bool = False,
    omit_transcript_if: Callable[[dict], bool] | None = None,
):
    data = _get_conversation_with_photos(
        uid,
        conversation_id,
        firestore_client=firestore_client,
        read_site=read_site,
        include_transcript_decode_status=include_transcript_decode_status,
        source_snapshot=source_snapshot,
    )
    if data and omit_transcript_if and omit_transcript_if(data):
        # Decide from the same snapshot before resolving a transcript pointer or decoding speech.
        data.pop('transcript_segments', None)
    return prepare_conversation_for_read(data, uid, defer_home_title=defer_home_title)


@with_photos(get_conversation_photos)
def _get_conversation_with_photos(
    uid,
    conversation_id,
    *,
    firestore_client: Any,
    read_site: FirestoreReadSite,
    include_transcript_decode_status: bool | Callable[[dict], bool],
    source_snapshot: 'firestore.DocumentSnapshot | None',
):
    snapshot = source_snapshot
    if snapshot is None:
        owner = (firestore_client if firestore_client is not None else db).collection('users').document(uid)
        snapshot = owner.collection(conversations_collection).document(conversation_id).get()
        record_document_read(read_site, FirestoreReadOutcome.HIT if snapshot.exists else FirestoreReadOutcome.MISS)
    conversation_data = document_data_with_revision(snapshot)
    if conversation_data is not None:
        verify_transcript = (
            include_transcript_decode_status(conversation_data)
            if callable(include_transcript_decode_status)
            else include_transcript_decode_status
        )
        if verify_transcript:
            _mark_transcript_decode_status(uid, conversation_data)
    return conversation_data


def get_conversation_raw_snapshot(
    uid: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
    field_paths: Optional[List[str]] = None,
    timeout: float | None = None,
    budget: Optional[ListReadBudget] = None,
) -> Optional[Dict[str, Any]]:
    """Return the stored conversation document with no read-path decoding.

    Self-heal recovery verification compares the byte length of the stored
    (compressed/encrypted) transcript field against the length recorded at
    admission. The decoded ``get_conversation`` path would decompress it and
    make every correct recovery look like content drift, so this read is the
    raw ``to_dict()`` snapshot only.

    With a request ``budget`` the read takes the budget's per-RPC timeout and no
    retry and is charged to it, so one blocked document read surfaces as
    :class:`ListReadBudgetExhausted` at the budget's deadline.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection('conversations').document(conversation_id)
    if budget is not None:
        snapshot = budgeted_document_get(ref, budget, field_paths=field_paths)
    else:
        kwargs = {} if field_paths is None else {'field_paths': field_paths}
        if timeout is not None:
            kwargs.update(timeout=timeout, retry=None)
        snapshot = ref.get(**kwargs)
    if not getattr(snapshot, 'exists', False):
        return None
    return snapshot.to_dict()


def resolve_sync_conversation_redirect(
    uid: str, conversation_id: str, *, firestore_client: Any = None, max_hops: int = 16
) -> Optional[str]:
    """Resolve an owner bridge; user deletion remains terminal at every hop."""
    resolved = resolve_snapshot(
        uid,
        conversation_id,
        client_factory=lambda: firestore_client if firestore_client is not None else get_firestore_client(),
        max_hops=max_hops,
    )
    return resolved.conversation_id if resolved is not None else None


@prepare_for_read(decrypt_func=prepare_conversation_for_read)
@with_photos(get_conversation_photos)
def _hydrate_sync_conversation_snapshot(
    uid: str,
    conversation_data: dict,
    *,
    firestore_client: Any = None,
    read_site: FirestoreReadSite = FirestoreReadSite.UNATTRIBUTED,
    include_transcript_decode_status: bool = False,
) -> Optional[dict]:
    record_document_read(read_site, FirestoreReadOutcome.HIT)
    if include_transcript_decode_status:
        _mark_transcript_decode_status(uid, conversation_data)
    return conversation_data


@read_origin('job:sync_operation_snapshot')
def get_sync_redirected_conversation(
    uid: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
    read_site: FirestoreReadSite = FirestoreReadSite.UNATTRIBUTED,
    include_transcript_decode_status: bool = False,
) -> Optional[dict]:
    """Hydrate one checked snapshot; mutations still reread/CAS independently."""
    return read_redirected(
        uid,
        conversation_id,
        client_factory=lambda: firestore_client if firestore_client is not None else get_firestore_client(),
        hydrate=(
            partial(_hydrate_sync_conversation_snapshot, include_transcript_decode_status=True)
            if include_transcript_decode_status
            else _hydrate_sync_conversation_snapshot
        ),
        read_current=(
            partial(get_conversation, include_transcript_decode_status=True)
            if include_transcript_decode_status
            else get_conversation
        ),
        read_site=read_site,
    )


def get_manual_speaker_receipt(uid: str, conversation_id: str, *, firestore_client: Any = None) -> dict:
    """The conversation's manual speaker receipt alone, without reading its transcript."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    snapshot = conversation_ref.get(field_paths=['manual_speaker_assignments', 'manual_speaker_assignments_compressed'])
    data = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
    if not data:
        return {}
    return decode_manual_speaker_assignments(
        uid, data.get('manual_speaker_assignments'), bool(data.get('manual_speaker_assignments_compressed'))
    )


def discover_public_conversation_owner(conversation_id: str, cached_uid: str = '') -> str:
    """Resolve a public owner from Firestore; cached hints never authorize access.

    IDs are not globally unique. Discovery accepts exactly one stored-id match,
    including private/deleted matches in the ambiguity check, and validates the
    actual users/{uid}/conversations/{id} path before trusting owner_uid.
    """
    from .firestore_read_metrics import FirestoreReadFamily, FirestoreReadMode, record_firestore_read

    fields = ['id', 'owner_uid', 'visibility', 'deleted', 'is_locked', 'recording', *PAIRING_READ_FIELDS]
    if cached_uid:
        snapshot = (
            db.collection('users')
            .document(cached_uid)
            .collection(conversations_collection)
            .document(conversation_id)
            .get(field_paths=fields)
        )
        record_document_read(
            FirestoreReadSite.PUBLIC_CONVERSATION_OWNER_CACHE,
            FirestoreReadOutcome.HIT if snapshot.exists else FirestoreReadOutcome.MISS,
        )
        candidates = [snapshot] if snapshot.exists else []
    else:
        candidates = []
    if not candidates:
        candidates = list(
            db.collection_group(conversations_collection)
            .where(filter=FieldFilter('id', '==', conversation_id))
            .select(fields)
            .limit(2)
            .stream()
        )
        record_firestore_read(FirestoreReadFamily.PUBLIC_CONVERSATION_OWNER, FirestoreReadMode.BOUNDED, len(candidates))
    if len(candidates) != 1:
        return ''
    snapshot = candidates[0]
    path = snapshot.reference.path.split('/')
    if len(path) != 4 or path[0] != 'users' or path[2:] != [conversations_collection, conversation_id]:
        return ''
    raw = snapshot.to_dict() or {}
    uid = path[1]
    if (
        raw.get('id') != conversation_id
        or raw.get('owner_uid', uid) != uid
        or raw.get('recording')
        or raw.get('visibility') not in {'shared', 'public'}
        or is_soft_deleted(raw)
        or is_pre_pairing_quarantined(raw)
        or raw.get('is_locked', False)
    ):
        return ''
    return uid


def get_public_shared_conversation_bounded(
    uid: str,
    conversation_id: str,
    *,
    firestore_client: Any = None,
) -> Optional[Dict[str, Any]]:
    """Read only public-chat fields and decode the transcript within fixed bounds."""
    client = account_deletion_firestore_client(firestore_client=firestore_client)
    user_ref = client.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    marker_ref = account_deletion_document(uid, firestore_client=client)
    # Use one bounded read on the customer data plane. Firestore can return the
    # snapshots in either order, including an explicit miss for an absent marker.
    snapshots = {
        doc.reference.path: doc
        for doc in client.get_all(
            [conversation_ref, marker_ref],
            field_paths=[
                'visibility',
                'recording',
                'deleted',
                'is_locked',
                *PAIRING_FIELDS,
                'v3_recording_ids',
                'started_at',
                'finished_at',
                'claims',
                'deleted_spans',
                'send_blocked_spans',
                *WITHDRAWAL_FIELDS,
                'v3_derived',
                'record_lane_owner',
                'sync_content_revision',
                'sync_live_target',
                'sync_merged_from',
                'external_data.merge_metadata',
                'merge_target_job_id',
                'transcript_segments_compressed',
                'transcript_segments',
                'has_transcript_corrections',
                'wipe_status',
            ],
        )
    }
    marker = snapshots[marker_ref.path]
    snapshot = snapshots[conversation_ref.path]
    record_document_read(
        FirestoreReadSite.USER_DELETION_WIPE_STATUS,
        FirestoreReadOutcome.HIT if marker.exists else FirestoreReadOutcome.MISS,
    )
    record_document_read(
        FirestoreReadSite.PUBLIC_SHARED_CHAT,
        FirestoreReadOutcome.HIT if snapshot.exists else FirestoreReadOutcome.MISS,
    )
    if not snapshot.exists or account_deletion_marker_blocks_access(
        marker_exists=marker.exists, raw_status=(marker.to_dict() or {}).get('wipe_status')
    ):
        return None
    raw = snapshot.to_dict()
    if not isinstance(raw, dict):
        return None

    if raw.get('recording') or is_soft_deleted(raw) or not pairing_allows(uid, raw, firestore_client=client):
        return None

    visibility = raw.get('visibility')
    is_locked = raw.get('is_locked', False)
    public_conversation: Dict[str, Any] = {'visibility': visibility, 'is_locked': is_locked}
    if not isinstance(visibility, str) or visibility not in {'shared', 'public'} or is_locked:
        return public_conversation
    try:
        public_conversation['transcript_segments'] = _decode_public_transcript_segments_bounded(
            uid,
            raw.get('transcript_segments'),
            compressed=raw.get('transcript_segments_compressed') is True,
            retain_anchors=True,
        )
    except ValueError:
        return None
    from utils.agent_capabilities.transcripts import project

    public_conversation.update(
        id=conversation_id, has_transcript_corrections=raw.get('has_transcript_corrections', False)
    )
    try:
        projected = project(uid, public_conversation, firestore_client=client)
        # The bounded mask takes its identity from the document path.
        source = SnapshotRow(dict(raw, id=conversation_id), snapshot)
        candidate = SnapshotRow.projected(source, {**raw, **projected})
        if raw.get('v3_audio_erased') or raw.get('v3_audio_purge_pending'):
            return None
        card = read_card(uid, conversation_id, candidate, firestore_client=client, for_search=True).view
        if not card:
            return None
        segments = projected['transcript_segments'] = card['transcript_segments']
        if (
            any(len(segment['text']) > _PUBLIC_TRANSCRIPT_MAX_SEGMENT_TEXT_CHARS for segment in segments)
            or len(json.dumps(segments, ensure_ascii=False).encode()) > _PUBLIC_TRANSCRIPT_MAX_DECODED_BYTES
        ):
            return None
        for segment in segments:
            for field in ('id', 'segment_id', 'start', 'end', 'speaker_id_scope'):
                segment.pop(field, None)
        projected.pop('id', None)
        projected.pop('has_transcript_corrections', None)
        return projected
    except ValueError:
        return None


@transcript_multipart.bounded_read_attempt
@_with_conversation_cursor_envelope
@prepare_for_read(decrypt_func=prepare_listed_conversation, complete_func=prepare_conversation_for_read)
@with_photos(get_conversation_photos)
def get_conversations(
    uid: str,
    limit: int = 100,
    offset: int = 0,
    include_discarded: bool = False,
    statuses: List[str] = [],
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    folder_id: Optional[str] = None,
    starred: Optional[bool] = None,
    date_field: str = 'created_at',
    *,
    metadata_only: bool = False,
    presentation: bool = False,
    cursor: Optional[str] = None,
    page_envelope: bool = False,
    cursor_page: Optional[Dict[str, Any]] = None,
    complete: bool = False,
):
    """``complete`` fails on an unreadable conversation, for a caller whose result replaces a stored one."""
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    if not include_discarded:
        conversations_ref = conversations_ref.where(filter=FieldFilter('discarded', '==', False))
    if len(statuses) > 0:
        conversations_ref = conversations_ref.where(filter=FieldFilter('status', 'in', statuses))

    if categories:
        conversations_ref = conversations_ref.where(filter=FieldFilter('structured.category', 'in', categories))

    if folder_id:
        conversations_ref = conversations_ref.where(filter=FieldFilter('folder_id', '==', folder_id))

    if starred is not None:
        conversations_ref = conversations_ref.where(filter=FieldFilter('starred', '==', starred))

    # Apply date range filters if provided
    if start_date:
        conversations_ref = conversations_ref.where(filter=FieldFilter(date_field, '>=', start_date))
    if end_date:
        conversations_ref = conversations_ref.where(filter=FieldFilter(date_field, '<=', end_date))

    # Sort — must match the range-filter field to satisfy Firestore index requirements
    sort_field = date_field if (start_date or end_date) else 'created_at'
    conversations_ref = conversations_ref.order_by(sort_field, direction=firestore.Query.DESCENDING)

    if metadata_only:
        # Support needs presence, never decoded content or photo hydration. Bound
        # the query itself, including discarded/deleted lifecycle evidence.
        fields = [
            'id',
            'started_at',
            'finished_at',
            'status',
            'postprocessing.status',
            'postprocessing_status',
            'audio_files',
            'transcript_segments_compressed',
            'discarded',
            'deleted',
        ]
        return [
            dict(doc.to_dict() or {}, id=doc.id)
            for doc in conversations_ref.select(fields).limit(limit).offset(offset).stream()
        ]

    return _collect_visible_conversation_page(
        conversations_ref,
        limit=limit,
        offset=offset,
        include_discarded=include_discarded,
        presentation=presentation,
        uid=uid,
        cursor=cursor,
        cursor_page=cursor_page,
        sort_field=sort_field,
        cursor_filters=dict(
            statuses=statuses,
            start_date=start_date,
            end_date=end_date,
            categories=categories,
            folder_id=folder_id,
            starred=starred,
        ),
    )


def get_conversations_count(
    uid: str,
    include_discarded: bool = False,
    statuses: Optional[List[str]] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    folder_id: Optional[str] = None,
    starred: Optional[bool] = None,
    sources: Optional[List[str]] = None,
    hide_home: bool = False,
    include_recordings: bool = False,
):
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    if not include_discarded:
        conversations_ref = conversations_ref.where(filter=FieldFilter('discarded', '==', False))
    if sources:
        # The archive's `sources=omi` must compose with the multi-status `in`
        # filter below. Firestore allows only one disjunctive `in` filter per
        # query, so a singleton source is an equality predicate, not a
        # degenerate `in` predicate.
        if len(sources) == 1:
            conversations_ref = conversations_ref.where(filter=FieldFilter('source', '==', sources[0]))
        else:
            conversations_ref = conversations_ref.where(filter=FieldFilter('source', 'in', sources))
    if statuses:
        if len(statuses) == 1:
            conversations_ref = conversations_ref.where(filter=FieldFilter('status', '==', statuses[0]))
        else:
            conversations_ref = conversations_ref.where(filter=FieldFilter('status', 'in', statuses))
    if categories:
        conversations_ref = conversations_ref.where(filter=FieldFilter('structured.category', 'in', categories))
    if folder_id:
        conversations_ref = conversations_ref.where(filter=FieldFilter('folder_id', '==', folder_id))
    if starred is not None:
        conversations_ref = conversations_ref.where(filter=FieldFilter('starred', '==', starred))
    if start_date:
        conversations_ref = conversations_ref.where(filter=FieldFilter('created_at', '>=', start_date))
    if end_date:
        conversations_ref = conversations_ref.where(filter=FieldFilter('created_at', '<=', end_date))
    if start_date or end_date:
        conversations_ref = conversations_ref.order_by('created_at', direction=firestore.Query.DESCENDING)
    result = conversations_ref.count().get()
    matching = int(result[0][0].value)
    matching -= conversation_visibility_counts.count_hidden(
        db.collection('users').document(uid).collection(conversations_collection),
        include_discarded=include_discarded,
        hide_home=hide_home,
        include_recordings=include_recordings,
        statuses=statuses,
        sources=sources,
        start_date=start_date,
        end_date=end_date,
        categories=categories,
        folder_id=folder_id,
        starred=starred,
    )
    return matching


def count_conversations_with_geolocation(uid: str, *, firestore_client: Any = None) -> int:
    """Approximate count of the user's conversations that carry a geolocation.

    Single-field ``geolocation.latitude != null`` aggregation, served by
    Firestore's automatic single-field index. Adding ``discarded == False``
    would combine an inequality with an equality and need a composite index
    that is not declared, so discarded conversations and redirect tombstones are included.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    conversations_ref = client.collection('users').document(uid).collection(conversations_collection)
    query = conversations_ref.where(filter=FieldFilter('geolocation.latitude', '!=', None))
    result = query.count().get()
    recording_count = query.where(filter=FieldFilter('recording', '==', True)).count().get()
    hidden = conversation_visibility_counts.count_early_with_geolocation(conversations_ref)
    return max(0, int(result[0][0].value or 0) - int(recording_count[0][0].value or 0) - hidden)


@transcript_multipart.bounded_read_attempt
@_with_conversation_cursor_envelope
@prepare_for_read(decrypt_func=prepare_listed_conversation)
def get_conversations_without_photos(
    uid: str,
    limit: int = 100,
    offset: int = 0,
    include_discarded: bool = False,
    statuses: List[str] = [],
    sources: Optional[List[str]] = None,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
    categories: Optional[List[str]] = None,
    folder_id: Optional[str] = None,
    starred: Optional[bool] = None,
    budget: Optional[ListReadBudget] = None,
    list_fields_only: bool = False,
    *,
    fields: Optional[Sequence[str]] = None,
    presentation: bool = False,
    include_recordings: bool = False,
    hide_home: bool = False,
    capture_only: bool = False,
    show_held: bool = False,
    cursor: Optional[str] = None,
    page_envelope: bool = False,
    cursor_page: Optional[Dict[str, Any]] = None,
    indexed_home: bool = False,
    metadata_only: bool = False,
    on_prepared=None,
    rewind_prepared: Optional[Callable[[int], None]] = None,
    home_cutoff: Optional[datetime] = None,
    home_branch: Optional[str] = None,
    list_route: Optional[str] = None,
):
    """
    Same as get_conversations but without loading photos.
    Much faster for list endpoints and bulk operations where full photo base64 isn't needed.

    With a request ``budget`` (#11831) the server-side ``offset()`` is charged
    before the query — Firestore bills and streams every skipped row, so a
    large offset consumes real read work — and the page's stream runs under
    the budget's per-RPC timeout with each fetched row charged. An offset
    that exhausts the allowance returns an empty, explicitly truncated page
    instead of pretending to be complete.

    ``home_branch`` reads one side of the default v3 Home's certified ``home_cutoff``
    (:mod:`database.home_visibility_index`): ``'recent'`` is the indexed ``created_at > cutoff``
    slice, ``'tail'`` the legacy scan from the cutoff down. Both bind the branch and cutoff into
    their cursor scope and reject a cursor from any other scope instead of falling back to offset.
    """
    if home_branch not in (None, 'recent', 'tail') or (home_branch is None) != (home_cutoff is None):
        raise ValueError('home_branch and home_cutoff are set together')
    collection = db.collection('users').document(uid).collection(conversations_collection)
    conversations_ref = collection
    hydrate_fields: Optional[List[str]] = None
    if list_fields_only and indexed_list_reads_enabled() and list_transcript.owner_certified(uid):
        # The archive list contract permits omitted transcript detail. Exclude
        # the large blob before download/decompression and correction-overlay
        # point reads, rather than fetching it and discarding it at the router.
        # Keep every other response field and all visibility/title metadata.
        from models.conversation import Conversation

        list_fields = set(Conversation.model_fields) - {'transcript_segments', 'transcript_segments_compressed'}
        list_fields.update(
            {
                v3_policy.END_RECORD,
                list_transcript.FIELD,
                list_transcript.SOURCE_VERSION,
                'home_source_version',
                'has_transcript_corrections',
                'manual_speaker_assignments',
                'manual_speaker_assignments_compressed',
                'data_protection_level',
                'user_title',
                'user_corrections_compressed',
                'deleted',
                'recording',
                *WITHDRAWAL_FIELDS,
                *PAIRING_FIELDS,
                'claims',
                'deleted_spans',
                'send_blocked_spans',
                'sync_live_target',
                'sync_content_revision',
                *list_transcript.SYNC_HINT_FIELDS,
                'home_hidden',
                'home_hidden_reason',
                'pre_pairing_quarantined',
                'dream_duplicate_of',
                'sync_bridge_pending',
                # held_for_notes evidence for the legacy Home list (show_held).
                'sync_processing_hold',
                'sync_batch_session_id',
                *home_step.WAIT_FIELDS,
                'relevance_decision',
                'sync_relevance_user_kept',
                'has_photos',
                'folder_user_set',
                'episode_id',
                'finalization_status',
                # The stored index bit, read so a legacy page can audit it (never returned to clients).
                home_visibility_index.FIELD,
                'notes_written_at',
                'v3_notes_written',
                *SETTLING_FIELDS,
                *SUMMARY_DEBT_FIELDS,
                *transcribing_hold.READ_FIELDS,
            }
        )
        hydrate_fields = sorted(list_fields)
    page_filters = []
    if not include_discarded:
        page_filters.append(FieldFilter('discarded', '==', False))
    if indexed_home or home_branch == 'recent':
        page_filters.append(FieldFilter(home_visibility_index.FIELD, '==', True))
    if home_branch == 'recent':
        page_filters.append(FieldFilter('created_at', '>', home_cutoff))
    if sources:
        # Keep the paginated list semantically identical to the count query;
        # see `get_conversations_count` for why a singleton is equality.
        if len(sources) == 1:
            page_filters.append(FieldFilter('source', '==', sources[0]))
        else:
            page_filters.append(FieldFilter('source', 'in', sources))
    if len(statuses) > 0:
        if len(statuses) == 1:
            page_filters.append(FieldFilter('status', '==', statuses[0]))
        else:
            page_filters.append(FieldFilter('status', 'in', statuses))

    if categories:
        page_filters.append(FieldFilter('structured.category', 'in', categories))

    if folder_id:
        page_filters.append(FieldFilter('folder_id', '==', folder_id))

    if starred is not None:
        page_filters.append(FieldFilter('starred', '==', starred))

    # Apply date range filters if provided
    if start_date:
        page_filters.append(FieldFilter('created_at', '>=', start_date))
    if end_date:
        page_filters.append(FieldFilter('created_at', '<=', end_date))

    for page_filter in page_filters:
        conversations_ref = conversations_ref.where(filter=page_filter)

    # Sort
    conversations_ref = conversations_ref.order_by('created_at', direction=firestore.Query.DESCENDING)
    first_page_ref = None
    if home_branch == 'tail':
        # Position at the cutoff, inclusive, instead of a range filter: the tail is exactly the
        # legacy query's order from there down, including any rows whose key is not a timestamp.
        first_page_ref = conversations_ref.start_at({'created_at': home_cutoff})

    def collect(query, fields, callback):
        positioned_query = first_page_ref
        if fields is not None:
            query = query.select(fields)
            if positioned_query is not None:
                positioned_query = positioned_query.select(fields)
        return _collect_visible_conversation_page(
            query,
            limit=limit,
            offset=offset,
            include_discarded=include_discarded,
            presentation=presentation,
            include_recordings=include_recordings,
            hide_home=hide_home,
            capture_only=capture_only,
            show_held=show_held,
            budget=budget,
            uid=uid,
            cursor=cursor,
            cursor_page=cursor_page,
            # Only certified Home reads use snapshot ids and separate evidence hydration.
            hydrate_fields=fields if hydrate_fields is not None else None,
            indexed_home=indexed_home,
            on_prepared=callback,
            cursor_filters=dict(
                statuses=statuses,
                sources=sources,
                start_date=start_date,
                end_date=end_date,
                categories=categories,
                folder_id=folder_id,
                starred=starred,
                **({'home_branch': home_branch, 'home_cutoff': home_cutoff} if home_branch else {}),
            ),
            strict_cursor=home_branch is not None,
            first_page_ref=positioned_query,
            list_route=list_route,
        )

    if hydrate_fields is None:
        return collect(conversations_ref, list(fields) if fields is not None else None, on_prepared)

    def full_page_fallback(reason: str):
        if budget is not None:
            budget.home_v1_replay = True
        # A replay can change order or visibility. Rewind just this branch,
        # preserving any indexed rows preceding a replay of the legacy tail.
        if published and rewind_prepared is not None:
            rewind_prepared(published)
        record_fallback(
            component='firestore_read',
            from_mode='projected',
            to_mode='full',
            reason=reason,
            outcome='degraded',
            log=logger,
        )
        return collect(conversations_ref, None, on_prepared)

    published = 0
    checkpoints = {}

    def attach_evidence(row):
        value = None if is_completed_rule_discard(row) else list_transcript.evidence(uid, row)
        if value is None:
            return False
        row.pop('_home_list_snapshot_id', None)
        row['home_list_transcript_evidence'] = value
        return True

    def publish(row, checkpoint):
        budget.check()
        try:
            prepared = prepare_listed_conversation(row, uid, read_budget=budget)
        except ListReadBudgetExhausted as error:
            budget.mark_exhausted(error.reason)
            raise
        budget.check()
        on_prepared(prepared, checkpoint)
        return prepared is not None

    def hydrate(missing) -> Optional[str]:
        if budget is not None:
            budget.home_v1_refill_rows += len(missing)
        # A certified account can still have stale or ineligible rows. Hydrate
        # only those rows. A newer snapshot may use the original checkpoint
        # if neither its ordering nor the fields used by the query changed.
        try:
            snapshots = budgeted_get_all(
                db, [collection.document(row['_home_list_snapshot_id']) for row in missing], budget
            )
        except ListReadBudgetExhausted as exc:
            if published:
                raise
            return 'timeout' if exc.reason == 'deadline' else 'capacity_full'
        full_rows = {doc.id: document_data_with_revision(doc) for doc in snapshots}
        visible = _visibility(
            include_discarded=include_discarded,
            presentation=presentation,
            include_recordings=include_recordings,
            hide_home=hide_home,
            capture_only=capture_only,
            show_held=show_held,
        )
        # Compare the containing map for a nested filter, since the projection
        # already reads that map. This conservatively replays category-filtered
        # pages if any part of their structured notes changed.
        page_keys = {'id', 'created_at', *(item.field_path.split('.')[0] for item in page_filters)}
        for row in missing:
            full = full_rows.get(row['_home_list_snapshot_id'])
            if not full or not row.get('updated_at') or not full.get('updated_at'):
                return 'input_missing'
            if any(type(row.get(key)) is not type(full.get(key)) or row.get(key) != full.get(key) for key in page_keys):
                return 'revision_changed'
            # datetime equality ignores Firestore timestamp precision below a microsecond.
            if (
                getattr(row.get('created_at'), 'nanosecond', 0) % 1000
                != getattr(full.get('created_at'), 'nanosecond', 0) % 1000
            ):
                return 'revision_changed'
            if not visible(full):
                return 'policy'
            row.clear()
            row.update(full)
        return None

    replay_reason = None

    def record_checkpoint(row, checkpoint):
        nonlocal published, replay_reason
        if rewind_prepared is None or checkpoints:
            checkpoints[id(row)] = checkpoint
            return
        if not attach_evidence(row):
            # Prepare a first verified row before a refill can time out.
            # Later gaps and pages that cannot return a prefix stay batched.
            if published or budget.large_conversation_page:
                checkpoints[id(row)] = checkpoint
                return
            replay_reason = hydrate([row])
            if replay_reason:
                checkpoints[id(row)] = checkpoint
                return
        publish(row, checkpoint)
        published += 1

    if budget is not None:
        budget.home_v1_projection = True
    rows = collect(
        conversations_ref,
        hydrate_fields,
        record_checkpoint if on_prepared is not None else None,
    )
    if replay_reason:
        return full_page_fallback(replay_reason)
    pending = rows[published:]
    missing = [row for row in pending if not attach_evidence(row)]
    if missing:
        replay_reason = hydrate(missing)
        if replay_reason:
            return full_page_fallback(replay_reason)
    if on_prepared is not None:
        for row in pending:
            shown = publish(row, checkpoints[id(row)])
            published += 1
            if not shown and budget.large_conversation_page and rewind_prepared is not None:
                # A released client takes a short page of this size for the end of the list.
                return full_page_fallback('malformed')
    return rows


class HomeCursorInvalid(ValueError):
    """An indexed Home continuation whose cursor no branch of this owner's cutoff issued."""


def get_home_hybrid_conversations(
    uid: str,
    *,
    limit: int,
    cutoff_at: datetime,
    cursor: Optional[str],
    cursor_page: Dict[str, Any],
    on_prepared=None,
    **options,
):
    """One default v3 Home page: the indexed slice above ``cutoff_at``, then the legacy tail.

    A cursorless page reads ``created_at > cutoff_at`` through ``home_list_visible`` and, once
    that slice is exhausted, fills the rest of the page from the legacy scan positioned at the
    cutoff. A continuation resumes whichever branch issued its cursor. ``cursor_page`` receives
    ``storage_rows``/``has_more``/``next_cursor``/``hidden_rows`` like a single read, plus
    ``home_branch`` (``recent``, ``tail`` or ``both``). Raises :class:`HomeCursorInvalid` for a
    cursor neither branch issued, so the caller restarts the client at page one.
    """
    common = dict(options, home_cutoff=cutoff_at)

    def read(branch, branch_limit, branch_cursor, report, consumed_before=0):
        prepared = None
        if on_prepared is not None:

            def prepared(row, checkpoint):
                checkpoint = dict(checkpoint, home_branch=branch)
                if isinstance(checkpoint.get('storage_rows'), int):
                    checkpoint['storage_rows'] += consumed_before
                on_prepared(row, checkpoint)

        return get_conversations_without_photos(
            uid,
            branch_limit,
            0,
            cursor=branch_cursor,
            cursor_page=report,
            home_branch=branch,
            on_prepared=prepared,
            **common,
        )

    branch = 'recent'
    if cursor is not None:
        # Each branch rejects the other's cursor before reading anything.
        report: Dict[str, Any] = {}
        try:
            rows = read('recent', limit, cursor, report)
        except HomeCursorInvalid:
            branch = 'tail'
        else:
            if report.get('has_more') or len(rows) >= limit:
                cursor_page.update(report, home_branch='recent')
                return rows
            recent_rows, recent_report = rows, report
    if cursor is None:
        recent_report = {}
        recent_rows = read('recent', limit, None, recent_report)
        if recent_report.get('has_more') or len(recent_rows) >= limit:
            cursor_page.update(recent_report, home_branch='recent')
            return recent_rows
    if branch == 'tail':
        report = {}
        try:
            rows = read('tail', limit, cursor, report)
        except HomeCursorInvalid:
            home_visibility_index.CURSOR_REFUSED.inc()
            raise
        cursor_page.update(report, home_branch='tail')
        return rows

    # The recent slice is exhausted: fill the rest of this page from the top of the tail.
    consumed = recent_report.get('storage_rows') or 0
    tail_report: Dict[str, Any] = {}
    tail_rows = read('tail', limit - len(recent_rows), None, tail_report, consumed_before=consumed)
    if consumed and not tail_report.get('storage_rows') and getattr(options.get('budget'), 'truncated', False):
        # The budget ran out before the tail gave a row. That is not the end: go on after the recent rows.
        tail_report.update(has_more=True, next_cursor=recent_report.get('next_cursor'))
    cursor_page.update(
        storage_rows=consumed + (tail_report.get('storage_rows') or 0),
        has_more=bool(tail_report.get('has_more')),
        hidden_rows=(recent_report.get('hidden_rows') or 0) + (tail_report.get('hidden_rows') or 0),
        next_cursor=tail_report.get('next_cursor'),
        home_branch='both' if recent_rows or not cursor else 'tail',
    )
    return [*recent_rows, *tail_rows]


def prepare_mcp_card_for_read(data, uid, *, read_budget: Optional[ListReadBudget] = None):
    if not data:
        return None
    source = SnapshotRow.projected(data, {**data, 'clock': None})
    prepared = prepare_conversation_for_read(source, uid, read_budget=read_budget)
    if prepared is not None:
        # The card mask omits span bounds, so hydration can synthesize an
        # arrival or replace a stored clock with the legacy fallback.
        prepared.update(arrival_at=data.get('arrival_at'), clock=data.get('clock'))
    return prepared


def _prepare_mcp_conversation_for_read(data, uid, *, read_budget: Optional[ListReadBudget] = None):
    deadline = data.pop('_mcp_multipart_read_deadline', None)
    fence = data.pop('_mcp_multipart_fence', None)
    raw = data.get('transcript_segments')
    if transcript_multipart.is_multipart(raw):
        from google.api_core.exceptions import GoogleAPICallError

        try:
            # Resolve explicitly so an unavailable child cannot become an empty page.
            with transcript_multipart.use_read_deadline(deadline), search_timing.step('multipart_fetch'):
                data['transcript_segments'] = decode_transcript_segments_blob(uid, raw, True)
        except (
            transcript_pointer.TranscriptPointerError,
            TranscriptSegmentsDecodeError,
            GoogleAPICallError,
            transcript_multipart.MultipartReadExpired,
        ) as error:
            transcript_omissions.record(error)
            data.pop('transcript_segments')
            data['_mcp_transcript_unavailable'] = True
    with search_timing.step('local_prep'):
        prepared = prepare_mcp_card_for_read(data, uid, read_budget=read_budget)
    if prepared is None:
        return None
    prepared.pop('transcript_correction_overlay', None)
    if deadline is not None and 'transcript_segments' in prepared:
        with search_timing.step('multipart_fence'):
            return _fence_mcp_multipart_read(uid, prepared, deadline, fence, read_budget)
    return prepared


def _fence_mcp_multipart_read(uid, prepared, deadline, fence, read_budget):
    from google.api_core.exceptions import GoogleAPICallError

    from database.account_deletion_marker import account_deletion_document

    client, cid, fields, include_discarded, legacy_overlay = fence
    card = client.collection('users').document(uid).collection(conversations_collection).document(cid)
    marker = account_deletion_document(uid, firestore_client=client)
    # A deletion can be recorded without changing the parent during child reads.
    removed = client.collection('users').document(uid).collection('deleted_conversations').document(cid)
    refs = [card, marker, removed]
    try:
        if read_budget is not None:
            read_budget.charge(len(refs))
        snapshots = {
            snap.reference.path: snap
            for snap in client.get_all(refs, field_paths=fields, timeout=deadline.remaining(), retry=None)
        }
        deadline.remaining()
    except (GoogleAPICallError, transcript_multipart.MultipartReadExpired) as exc:
        raise conversation_markers.ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    if any(ref.path not in snapshots for ref in refs) or type(snapshots[removed.path].exists) is not bool:
        raise conversation_markers.ConversationMarkersUnavailable('Incomplete conversation visibility check')
    if snapshots[removed.path].exists:
        return None
    deletion = snapshots[marker.path]
    if account_deletion_marker_blocks_access(
        marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
    ):
        return None
    current = snapshots[card.path].to_dict()
    if not current or not is_visible_conversation(current, include_discarded=include_discarded, presentation=True):
        return None
    if current.get('is_locked'):
        prepared.pop('transcript_segments')
        prepared['is_locked'] = True
        return prepared

    # Current correction writers update the parent and the side doc together.
    # A legacy side-only snapshot stays pinned unless the parent acquires an inline overlay.
    raw = current.get('transcript_segments')
    revision = None
    valid_revision = not transcript_multipart.is_multipart(raw)
    if not valid_revision:
        if current.get('has_transcript_corrections') and current.get('transcript_correction_overlay') is None:
            current['transcript_correction_overlay'] = legacy_overlay
        if not current.get('has_transcript_corrections') or current.get('transcript_correction_overlay') is not None:
            revision = _mcp_multipart_revision(uid, client, cid, current, raw)
        valid_revision = revision is not None
    if not valid_revision or revision != prepared['_mcp_multipart_revision'] or deadline.expired():
        prepared.pop('transcript_segments')
        prepared['_mcp_transcript_unavailable'] = True
        if valid_revision:
            prepared['_mcp_multipart_revision'] = revision
    else:
        prepared['_mcp_multipart_read_deadline'] = deadline
    return prepared


def _mcp_multipart_revision(
    uid: str,
    client: Any,
    doc_id: str,
    data: Dict[str, Any],
    raw: Any,
    *,
    budget: Optional[ListReadBudget] = None,
) -> Optional[str]:
    from google.api_core.exceptions import GoogleAPICallError

    from database import review_store
    from utils.agent_capabilities.transcripts import load_overlay_document

    try:
        manifest = transcript_multipart.Manifest.parse(raw)
        if manifest.conversation_id != doc_id:
            return None
        correction_digest = None
        if data.get('has_transcript_corrections'):
            overlay = data.get('transcript_correction_overlay')
            if overlay is None:
                # Bind and render from the same legacy side document snapshot.
                overlay = load_overlay_document(uid, doc_id, firestore_client=client, read_budget=budget)
                data['transcript_correction_overlay'] = overlay
            correction_digest = review_store.fingerprint(overlay)
    except (transcript_multipart.InvalidMultipartTranscript, review_store.ReviewConflict, GoogleAPICallError):
        return None
    return manifest.paging_revision(
        enhanced=data.get('data_protection_level') == 'enhanced',
        compressed=bool(data.get('transcript_segments_compressed')),
        correction_digest=correction_digest,
    )


@prepare_for_read(decrypt_func=_prepare_mcp_conversation_for_read, read_budget_arg='budget')
def get_mcp_conversations_by_id(
    uid: str,
    conversation_ids: List[str],
    *,
    include_transcript: bool,
    include_discarded: bool = False,
    firestore_client: Any = None,
    extra_field_paths: Optional[List[str]] = None,
    expected_transcript_revision: Optional[str] = None,
    budget: Optional[ListReadBudget] = None,
) -> List[Dict[str, Any]]:
    """Return MCP card fields and transcript. An empty expected revision is a legacy inline cursor."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    conversations_ref = client.collection('users').document(uid).collection(conversations_collection)
    doc_refs = [conversations_ref.document(str(conversation_id)) for conversation_id in conversation_ids]
    field_paths = list(
        MCP_CONVERSATION_TRANSCRIPT_FIELD_PATHS if include_transcript else MCP_CONVERSATION_CARD_FIELD_PATHS
    )
    if transcribing_hold.home_transcription_presentation_gate_enabled():
        field_paths.extend(transcribing_hold.READ_FIELDS)
    if extra_field_paths:
        field_paths.extend(extra_field_paths)
    deadline = transcript_multipart.ReadDeadline.start(
        budget.rpc_timeout() if budget is not None else transcript_multipart.READ_ATTEMPT_SECONDS
    )
    with search_timing.step('parent_batch_get'):
        docs = budgeted_get_all(client, doc_refs, budget, field_paths=list(dict.fromkeys(field_paths)))
        search_timing.count_parents(len(docs))
    conversations_by_id: Dict[str, Dict[str, Any]] = {}
    for doc in docs:
        if not doc.exists:
            continue
        data = document_data_with_revision(doc)
        if data is None:
            continue
        if not is_visible_conversation(data, include_discarded=include_discarded, presentation=True):
            continue
        raw = data.get('transcript_segments')
        revision = None
        if transcript_multipart.is_multipart(raw):
            search_timing.count_multipart()
            if not data.get('is_locked'):
                legacy = data.get('transcript_correction_overlay') is None
                if not deadline.expired():
                    revision = _mcp_multipart_revision(uid, client, doc.id, data, raw, budget=budget)
                if revision is None:
                    data['_mcp_transcript_unavailable'] = True
                elif expected_transcript_revision is None or expected_transcript_revision == revision:
                    data['_mcp_multipart_revision'] = revision
                    data['_mcp_multipart_read_deadline'] = deadline
                    data['_mcp_multipart_fence'] = (
                        firestore_client or transcript_multipart.get_data_plane_firestore_client(),
                        doc.id,
                        [*dict.fromkeys(field_paths), 'wipe_status'],
                        include_discarded,
                        data.get('transcript_correction_overlay') if legacy else None,
                    )
                else:
                    data['_mcp_multipart_revision'] = revision
            if revision is None:
                data.pop('transcript_segments')
        if expected_transcript_revision is not None and expected_transcript_revision != (revision or ''):
            # The handler still checks current visibility and access before it returns restart.
            data.pop('transcript_segments', None)
        data['id'] = doc.id
        conversations_by_id[doc.id] = data
    try:
        with search_timing.step('marker_verify'):
            marker_deadline = deadline if include_transcript else None
            removed = conversation_markers.deleted_ids(
                uid, list(conversations_by_id), client=client, budget=budget, read_deadline=marker_deadline
            )
            if include_transcript and conversations_by_id:
                deadline.remaining()
    except transcript_multipart.MultipartReadExpired as exc:
        if budget is None:
            raise
        budget.mark_exhausted('deadline')
        raise ListReadBudgetExhausted('deadline') from exc
    return [
        conversations_by_id[str(conversation_id)]
        for conversation_id in conversation_ids
        if str(conversation_id) in conversations_by_id and str(conversation_id) not in removed
    ]


def _read_export_conversation(doc, uid, deadline):
    def read(snapshot):
        data = snapshot.to_dict()
        return SnapshotRow(data, snapshot) if data and getattr(snapshot, 'create_time', None) else data

    raw = read(doc)
    if not transcript_multipart.is_multipart((raw or {}).get('transcript_segments')):
        return prepare_conversation_for_read(raw, uid)

    try:
        with transcript_multipart.use_read_deadline(deadline):
            deadline.remaining()
            prepared = prepare_conversation_for_read(raw, uid)
            deadline.remaining()
            return prepared
    except (transcript_multipart.MultipartReadExpired, transcript_pointer.MultipartPointerReadExpired):
        # An expired page snapshot cannot authorize another attempt. Refresh
        # just this row and use its new lifetime; a second failure aborts export.
        check_portability_read()
        transcript_pointer.clear_memo()
        deadline = transcript_multipart.ReadDeadline.start()
        with transcript_multipart.use_read_deadline(deadline):
            latest = read(doc.reference.get(timeout=deadline.remaining(), retry=None))
            prepared = prepare_conversation_for_read(latest, uid)
            deadline.remaining()
            return prepared


def iter_all_conversations(
    uid: str,
    batch_size: int = 400,
    include_discarded: bool = True,
    *,
    include_recordings: bool = False,
    on_read: Callable[[Mapping[str, Any]], None] | None = None,
):
    """Yield all conversations for a user, decrypted, in batches. Used for streaming data export."""
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    if not include_discarded:
        conversations_ref = conversations_ref.where(filter=FieldFilter('discarded', '==', False))
    conversations_ref = conversations_ref.order_by('created_at', direction=firestore.Query.DESCENDING)
    cursor = None
    while True:
        batch_ref = conversations_ref.limit(batch_size)
        if cursor is not None:
            batch_ref = batch_ref.start_after(cursor)
        deadline = transcript_multipart.ReadDeadline.start()
        snapshots = list(iter_portability_guarded(batch_ref.stream()))
        # Account export observes even hidden cards. A pending deletion can
        # precede any change to the card itself. Read only marker existence.
        deleted = export_deleted_ids(uid, [doc.id for doc in snapshots]) if on_read is not None else set()
        for doc in snapshots:
            check_portability_read()
            row = doc.to_dict() or {}
            if on_read is not None:
                metadata = {**row, 'id': doc.id}
                if doc.id in deleted or withdrawn(row):
                    on_read({**metadata, 'deleted': True})
                    continue
                on_read(metadata)
            if is_soft_deleted(row):
                continue  # Never exported, and a merged source may already have lost its parts.
            conv = _read_export_conversation(doc, uid, deadline)
            if conv is None:
                continue
            if not is_visible_conversation(
                conv, include_discarded=include_discarded, include_recordings=include_recordings
            ):
                continue
            check_portability_read()
            yield conv
        if len(snapshots) < batch_size:
            break
        cursor = snapshots[-1]


def mark_playback_deferred(uid: str, conversation_id: str, epoch: str) -> bool:
    """Write opaque rollback metadata without reading or recreating the owner."""
    ref = db.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    try:
        ref.update({'playback_eager_epoch': epoch})
    except NotFound:
        return False
    return True


def get_conversation_quarantine_status(
    uid: str, conversation_id: str, *, firestore_client: Any = None
) -> Literal['quarantined', 'missing', 'active']:
    """Raw point lookup distinguishing quarantined, missing/deleted, and active conversation rows."""
    client = firestore_client if firestore_client is not None else db
    snap = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id).get()
    if not getattr(snap, 'exists', False):
        return 'missing'
    data = snap.to_dict() or {}
    if data.get('deleted'):
        return 'missing'
    if is_pre_pairing_quarantined(data):
        return 'quarantined'
    return 'active'


@after_write('conversations')
def update_conversation(
    uid: str,
    conversation_id: str,
    update_data: dict,
    *,
    record_owner_out: dict | None = None,
    expected_audio_files: list[dict] | None = None,
    saved_audio_files_out: list[dict] | None = None,
    only_if_folder_unassigned: bool = False,
) -> bool:
    """Return False for a gone owner or a refused write, including an already assigned or user-chosen folder.

    saved_audio_files_out requires an exact expected list and receives the stored files with aliases and packing.
    """
    lifecycle_fields = _LIFECYCLE_FIELDS.intersection(update_data)
    if lifecycle_fields:
        raise ValueError(
            'lifecycle fields may only be changed through utils.conversations.lifecycle: '
            + ', '.join(sorted(lifecycle_fields))
        )
    doc_ref = db.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    for attempt in range(_VISIBILITY_PATCH_ATTEMPTS):
        try:
            committed = _update_conversation_once(
                uid,
                conversation_id,
                doc_ref,
                update_data,
                record_owner_out=record_owner_out,
                expected_audio_files=expected_audio_files,
                saved_audio_files_out=saved_audio_files_out,
                only_if_folder_unassigned=only_if_folder_unassigned,
            )
            break
        except _VisibilityPatchRaced:
            # The index bit is computed from the snapshot this write was fenced on. A concurrent
            # write moved the row: re-read, restamp from the new state, and try again.
            if attempt + 1 == _VISIBILITY_PATCH_ATTEMPTS:
                raise FailedPrecondition('conversation kept changing during a visibility update')
    if committed is None:
        return False
    doc_snapshot = committed
    invalidate_people_stats_cache(uid)
    if _SEARCH_INDEXED_FIELD_ROOTS.intersection(str(key).split('.', 1)[0] for key in update_data):
        _sync_conversation_search_index(uid, conversation_id)
    before = doc_snapshot.to_dict() or {}
    if (
        update_data.get('audio_files')
        and before.get('recording') is True
        and not before.get('deleted')
        and not before.get('v3_pending')
    ):
        # Audio metadata can land after a v3 recording was reconciled (sync finalize, merges,
        # projection repair). Re-arm the builder so its conversation gains the recording pieces.
        from utils.conversations.v3.triggers import changed

        try:
            changed(uid, conversation_id, source='audio_rearm')
        except Exception as error:  # the write committed; opening the conversation rebuilds its pieces
            logger.warning('v3 audio re-arm deferred exception_type=%s', type(error).__name__)
    return True


_VISIBILITY_PATCH_ATTEMPTS = 3


class _VisibilityPatchRaced(Exception):
    pass


def _update_conversation_once(
    uid,
    conversation_id,
    doc_ref,
    update_data,
    *,
    record_owner_out,
    expected_audio_files,
    only_if_folder_unassigned,
    saved_audio_files_out=None,
):
    """One fenced attempt; returns the pre-write snapshot, or None when the row is gone."""
    doc_snapshot = doc_ref.get()
    if not doc_snapshot.exists:
        return None
    current = doc_snapshot.to_dict() or {}
    generated = any(str(key).partition('.')[0] in {'structured', 'apps_results'} for key in update_data)
    if (generated or 'recording' in update_data) and recording_writes.recording_refused(current, 'patch'):
        return None
    if only_if_folder_unassigned and (
        current.get('folder_user_set') or current.get('folder_id') or current.get('deleted')
    ):
        return None
    transcript_pointer.require_own_reference(uid, conversation_id, update_data, 'update')
    changes_transcript = 'transcript_segments' in update_data

    if changes_transcript and transcript_multipart.is_multipart(current.get('transcript_segments')):
        raise transcript_multipart.InvalidMultipartTranscript('multipart updates require a transcript transaction')

    if changes_transcript:
        update_data = dict(update_data)
        update_data.pop('manual_speaker_assignments', None)
        update_data.pop('manual_speaker_assignments_compressed', None)
        if current.get('has_transcript_corrections'):
            update_data.pop('transcript_segments')
            update_data.pop('transcript_segments_compressed', None)
        elif current.get('manual_speaker_assignments') is not None:
            receipt = decode_manual_speaker_assignments(
                uid, current['manual_speaker_assignments'], bool(current.get('manual_speaker_assignments_compressed'))
            )
            if receipt:
                segments = _decode_transcript_segments_strict(
                    uid, update_data['transcript_segments'], bool(update_data.get('transcript_segments_compressed'))
                )
                update_data['transcript_segments'] = apply_manual_assignments(segments, receipt)

    stored = current.get('audio_files') or []
    if saved_audio_files_out is not None:
        files = prepare_rebuilt_list(uid, conversation_id, current, expected_audio_files, update_data['audio_files'])
        if files is None:
            return None
        update_data = {**update_data, 'audio_files': files}
    elif expected_audio_files is not None and audio_files_revision(stored) != audio_files_revision(
        expected_audio_files
    ):
        raise AudioFilesChanged('audio projection changed')

    if record_owner_out is not None:
        owner = doc_snapshot.to_dict().get('record_lane_owner')
        if owner in {'batch_live_v1', 'batch_sync_v1'}:
            record_owner_out[conversation_id] = owner
    doc_level = current.get('data_protection_level', 'standard')
    if saved_audio_files_out is None and isinstance(update_data.get('audio_files'), list):
        update_data = {**update_data, 'audio_files': retain_aliases(update_data['audio_files'], stored)}
    prepared_data = _prepare_conversation_for_write(
        update_data, uid, doc_level, conversation_id=conversation_id, conversation_state=doc_snapshot.to_dict()
    )
    guard_match_score_size(prepared_data, doc_snapshot.to_dict(), getattr(doc_ref, 'path', None))
    # A created_at move can carry an unstamped row above an owner's Home index cutoff, so it
    # restamps (from the fenced snapshot) like a change to either source flag. Callers that
    # echo the stored created_at back keep the plain, unfenced write.
    changes_visibility = any(flag in prepared_data for flag in home_visibility_index.FLAGS) or (
        'created_at' in prepared_data and prepared_data['created_at'] != current.get('created_at')
    )
    if changes_visibility:
        home_visibility_index.stamp(prepared_data, doc_snapshot.to_dict())
    try:
        unchanged = bool(prepared_data) and firestore_write_equality.same_patch(current, prepared_data)
    except (ValueError, TypeError, OverflowError, RecursionError):
        unchanged = False  # Transforms and other uncomparable values still use Firestore's write path.
    if unchanged:
        if saved_audio_files_out is not None:
            saved_audio_files_out.extend(current['audio_files'])
        return doc_snapshot
    requires_precondition = generated or (
        only_if_folder_unassigned or expected_audio_files is not None or changes_visibility or changes_transcript
    )
    fence = lambda: get_firestore_client().write_option(last_update_time=doc_snapshot.update_time)  # noqa: E731
    try:
        if not requires_precondition:
            home_feed_writer.update_conversation_unfenced(doc_ref, prepared_data, current, fence)
        else:
            # Fence folder assignment, source flags and audio inventory against concurrent updates.
            with home_feed_writer.fenced_known_dirty(home_feed_writer.dirty_receipt_path(doc_ref, current)):
                doc_ref.update(prepared_data, option=fence())
    except FailedPrecondition as exc:
        if expected_audio_files is not None:
            raise AudioFilesChanged('audio projection changed during update') from exc
        if not requires_precondition:
            raise
        raise _VisibilityPatchRaced() from exc
    except NotFound:
        # The conversation was deleted between the existence read above and
        # this commit. The contract of this function is to report a gone owner
        # as False — not to raise — so callers like the pusher's private-cloud
        # audio sync take their designed gone-owner path (stop syncing, release
        # the audio budget) instead of logging an ERROR and retrying forever.
        return None
    if saved_audio_files_out is not None:
        saved_audio_files_out.extend(prepared_data['audio_files'])
    return doc_snapshot


def claim_record_lane_owner(uid: str, conversation_id: str, owner: str, expected_updated_at, *, firestore_client=None):
    """CAS against the caller's loaded revision: one owner, zero added reads."""
    if owner not in {'batch_live_v1', 'batch_sync_v1', 'legacy_final_pass_v1'} or expected_updated_at is None:
        return None
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    try:
        result = ref.update(
            {'record_lane_owner': owner}, option=client.write_option(last_update_time=expected_updated_at)
        )
    except (NotFound, FailedPrecondition):
        return None
    return result.update_time


def refresh_conversation_after_chat_edit(uid: str, conversation_id: str) -> None:
    """Reconcile derived conversation views after an edit or inverse commits."""
    invalidate_people_stats_cache(uid)
    _sync_conversation_search_index(uid, conversation_id)


def record_batch_enrichment(uid: str, source, source_version, results: dict) -> None:
    """Commit apps and their replay checkpoint together on the same settled source.

    Without ``source_version`` the content revision and owner epoch that ``source`` names must still be current.
    """
    from database.conversation_effect_fence import require_active_account, require_conversation_not_tombstoned

    client = get_firestore_client()
    ref = client.collection('users').document(uid).collection(conversations_collection).document(source.conversation_id)

    @firestore.transactional
    def commit(transaction):
        require_active_account(transaction, client, uid)
        if source_version is None:
            source.validate(transaction, client, uid)
            transaction.update(ref, results)
            return
        require_conversation_not_tombstoned(transaction, client, uid, source.conversation_id)
        transaction.update(ref, results, option=firestore.LastUpdateOption(source_version))

    commit(client.transaction())


def update_unchanged_conversation(
    uid: str, conversation_id: str, version, patch: dict, *, firestore_client: Any = None
):
    """Update exactly the row that was read at ``version`` and return its new version. Reads nothing."""
    from database.conversation_effect_fence import ConversationEffectSourceChanged

    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    try:
        return ref.update(patch, option=firestore.LastUpdateOption(version)).update_time
    except (FailedPrecondition, NotFound) as error:
        raise ConversationEffectSourceChanged('conversation changed since it was read') from error


def record_demand_enrichment_checkpoint(
    uid: str, conversation_id: str, digest: str, *, firestore_client: Any = None, **marks: Any
) -> bool:
    """Blind metadata-only checkpoint. Never recreate a removed conversation."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    try:
        ref.update({'demand_enrichment_applied_hash': digest, **marks})
    except NotFound:
        return False
    return True


def update_conversation_chat(uid: str, conversation_id: str, expected: dict, update_data: dict) -> dict:
    """Apply a confirmed correction without touching transcript or lifecycle fields."""
    raw = get_conversation_raw_snapshot(uid, conversation_id)
    if raw is None:
        raise PermissionError('Conversation removed')
    prepared = _prepare_conversation_for_write(
        update_data, uid, raw.get('data_protection_level', 'standard'), conversation_id=conversation_id
    )
    # The general codec also prepares summary enrollment metadata. A manual
    # chat edit owns only its requested fields and correction encoding; carrying
    # those derived fields would fail the chat allowlist (or re-enroll debt).
    prepared = {
        key: value for key, value in prepared.items() if key in update_data or key == 'user_corrections_compressed'
    }
    after = chat_edits.apply_update(uid, 'conversation', conversation_id, expected, prepared)
    refresh_conversation_after_chat_edit(uid, conversation_id)
    return after


def try_claim_conversation_memory_analytics(uid: str, conversation_id: str, firestore_client: Any = None) -> bool:
    """Atomically claim the one analytics success slot for a conversation.

    The marker lives in Firestore under the authoritative conversation document,
    rather than in a best-effort cache. ``create`` is atomic: the caller that
    creates the marker is the only caller allowed to capture the optional
    analytics event; an existing marker means a retry/re-finalization must not
    emit again. It deliberately has no TTL, so Redis loss, cache eviction, and
    arbitrary retry windows cannot re-open the slot.

    Callers must treat storage errors as *not acquired*. This is telemetry-only:
    failing closed avoids a possible duplicate and must never interrupt the
    underlying conversation extraction.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    marker_ref = conversation_ref.collection('analytics_markers').document('conversation_memories_extracted')
    try:
        marker_ref.create({'created_at': firestore.SERVER_TIMESTAMP})
        return True
    except AlreadyExists:
        return False


def create_audio_files_from_chunks(
    uid: str,
    conversation_id: str,
    *,
    listed_chunks: Optional[List[dict]] = None,
) -> List[AudioFile]:
    """Group stored chunks into playback files, splitting at uncovered ends or overlaps."""
    chunks = list_audio_chunks(uid, conversation_id, source_identity=True) if listed_chunks is None else listed_chunks
    if not chunks:
        return []

    audio_files = []
    for group in group_playback_parts(chunks, gap_threshold=90):
        if file := _finalize_audio_file_group(uid, conversation_id, group, audio_files):
            audio_files.append(file)
    return audio_files


def _edit_visible_conversation(uid, conversation_id, patch):
    owner = db.collection('users').document(uid)
    ref = owner.collection(conversations_collection).document(conversation_id)

    @firestore.transactional
    def apply(transaction):
        snapshot = ref.get(transaction=transaction)
        if not snapshot.exists or conversation_markers.deleted_in(
            transaction, owner, conversation_id, (snapshot.to_dict() or {}).get('id')
        ):
            return False
        transaction.update(ref, patch)
        return True

    return run_transactional(db, apply)


@after_write('conversations')
def update_conversation_title(uid: str, conversation_id: str, title: str):
    if not _edit_visible_conversation(
        uid, conversation_id, {'structured.title': title, 'user_title': title, 'summary_due_at': None}
    ):
        return False
    _sync_conversation_search_index(uid, conversation_id)
    return True


@after_write('conversations')
def update_conversation_summary(uid: str, conversation_id: str, app_id: Optional[str], content: str) -> str:
    """
    Update the conversation's displayed summary.

    If app_id is None: writes to structured.overview (default backend overview)
    and removes the structured sections projection.  Sections are a structured
    representation of the generated overview; once a user edits the overview,
    retaining them would expose stale evidence or let a client compose the old
    note after the new text.
    If app_id is set: rewrites the matching apps_results entry's content.

    The read and write are one transaction so the edit cannot be based on a
    stale app-result array, and both paths advance ``updated_at`` together with
    the content mutation.

    Returns:
        'ok' on success, 'not_found' if conversation missing,
        'app_result_not_found' if app_id given but no matching apps_results entry,
        'app_result_ambiguous' if multiple entries share that app_id.
    """
    from database.conversation_processing_result import cleared_native_visibility

    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)

    @firestore.transactional
    def _update(transaction) -> str:
        doc_snapshot = conversation_ref.get(transaction=transaction)
        if not doc_snapshot.exists:
            return 'not_found'

        updated_at = datetime.now(timezone.utc)
        if app_id is None:
            transaction.update(
                conversation_ref,
                {
                    'structured.overview': content,
                    # Later processing keeps the user's own words, and a first summary is no longer
                    # owed; clearing the text hands the overview back to Omi.
                    'user_overview': content if content.strip() else None,
                    **({'summary_due_at': None} if content.strip() else {}),
                    'structured.sections': firestore.DELETE_FIELD,
                    'updated_at': updated_at,
                    **cleared_native_visibility(doc_snapshot.to_dict() or {}, has_notes=bool(content.strip())),
                },
            )
            return 'ok'

        raw = doc_snapshot.to_dict() or {}
        stored_results = raw.get('apps_results') or []
        apps_results = copy.deepcopy(stored_results) if isinstance(stored_results, list) else []
        if sum(isinstance(entry, dict) and entry.get('app_id') == app_id for entry in apps_results) > 1:
            return 'app_result_ambiguous'
        for entry in apps_results:
            if isinstance(entry, dict) and entry.get('app_id') == app_id:
                entry['content'] = content
                transaction.update(conversation_ref, {'apps_results': apps_results, 'updated_at': updated_at})
                return 'ok'
        return 'app_result_not_found'

    result = run_transactional(db, _update)
    if result == 'ok' and app_id is None:
        _sync_conversation_search_index(uid, conversation_id)
    return result


@after_write('conversations')
def update_conversation_segment_text(
    uid: str, conversation_id: str, segment_id: str, text: str, *, firestore_client: Any = None
) -> str:
    """Correct a captured segment through an encrypted, journaled projection."""
    from database.review_transcript_changes import edit_user_segment

    return edit_user_segment(uid, conversation_id, segment_id, text, firestore_client=firestore_client)


def delete_conversation_photos(uid: str, conversation_id: str) -> int:
    """
    Delete all photos in a conversation's photos subcollection.

    IMPORTANT: Firestore does NOT cascade delete subcollections when you delete
    a parent document. This function must be called before deleting a conversation.

    Args:
        uid: User ID
        conversation_id: Conversation ID

    Returns:
        Number of photos deleted
    """
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    photos_ref = conversation_ref.collection('photos')

    photos = photos_ref.select([]).stream()
    deleted_count = 0

    # Delete in batches of 500 (Firestore batch limit)
    batch = db.batch()
    batch_count = 0

    for photo_doc in photos:
        batch.delete(photo_doc.reference)
        batch_count += 1
        deleted_count += 1

        if batch_count >= 500:
            batch.commit()
            batch = db.batch()
            batch_count = 0

    # Commit remaining
    if batch_count > 0:
        batch.commit()

    return deleted_count


def delete_pipeline_ledger_row(uid: str, conversation_id: str, *, enforce_legal_hold: bool = True) -> None:
    recording_facts.delete_for_conversation(
        uid, conversation_id, firestore_client=db, enforce_legal_hold=enforce_legal_hold
    )


def delete_conversation(uid, conversation_id, *, merged_into=None, erase_later=False, merge_claim=None):
    """Delete a conversation and every subcollection underneath it.

    ``delete_document`` checks the merge claim and schedules deferred audio erasure in the same commit when requested.

    Firestore deletes do not cascade. Enumerate all children, including photos, provider transcripts,
    Hume predictions and analytics markers. Once the parent is gone, even the account wipe cannot
    find these records because it walks existing documents.
    """
    speaker_auto_enroll.retract_conversation(uid, conversation_id, firestore_client=db)
    try:
        # A deleted capture must not stay listed as a member of its event.
        leave_capture_group(uid, conversation_id, sticky=False, close=True, firestore_client=db)
    except Exception:
        logger.warning('capture group cleanup failed before delete conversation=%s', conversation_id)
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    for sub in conversation_ref.collections():
        if merge_claim is not None and sub.id == transcript_multipart.COLLECTION:
            continue  # The parent delete can still be refused. It takes the parts with it.
        delete_collection_recursive(sub, client=db)
    from database.go_conversation_purge import delete_document

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.USER_DELETE):
        delete_document(
            db, conversation_ref, uid, conversation_id, merged_into, erase_later=erase_later, merge_claim=merge_claim
        )
    stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=db)
    from config.stt_cap_dispatch import any_execution_admission_enabled

    if any_execution_admission_enabled(uid):
        processing_backlog.remove(uid, conversation_id)
    # Corrections and the automatic summary retry marker are sibling owner documents, not children.
    user_ref.collection('transcript_corrections').document(conversation_id).delete()
    user_ref.collection('summary_auto_retry').document(conversation_id).delete()
    # The in-flight ledger is a sibling; merges preserve content and stay permitted under legal hold.
    kwargs = {'enforce_legal_hold': False} if (merged_into or merge_claim) else {}
    delete_pipeline_ledger_row(uid, conversation_id, **kwargs)
    invalidate_people_stats_cache(uid)
    from database.proactivity import purge_source_items

    purge_source_items(uid=uid, source_kind='conversation', source_id=conversation_id, firestore_client=db)
    # A shadow metric writer can have read the parent just before deletion and
    # committed a child after our first enumeration. Its transaction prevents
    # writes once the parent is gone; this second sweep catches that narrow
    # pre-delete commit without leaving an orphan under a missing parent.
    for sub in conversation_ref.collections():
        delete_collection_recursive(sub, client=db)
    reason = "merge" if merged_into or merge_claim else "explicit_delete"
    delete_for(reason, _delete_conversation_search_index, uid, conversation_id)


def _requires_full_conversation_delete(data: Mapping[str, Any]) -> bool:
    """True when a conversation may own subcollections, photos, offloaded blobs, or sync lineage."""
    if (
        data.get('has_photos')
        or data.get('has_transcript_corrections')
        or data.get('sync_batch_session_id')
        or data.get('sync_merged_from')
        or data.get('audio_files')
        or data.get('transcript_parts_present')
        or data.get('listen_batch_producer')
        or data.get('status') in ('in_progress', 'processing')
    ):
        return True
    if data.get('screen_frames_revision') is not None or data.get('screen_frames_env_state') is not None:
        return True
    if (
        data.get(transcript_multipart.STAGED_FIELD) is not None
        or data.get(transcript_multipart.PRIOR_FIELD) is not None
    ):
        return True
    if isinstance(data.get('transcript_segments'), dict):
        return True
    return False


def delete_imported_limitless_conversations(
    uid: str,
    *,
    firestore_client: Any = None,
    batch_size: int = 200,
) -> Dict[str, Any]:
    """Selectively delete imported Limitless conversations for ``uid`` without touching pendant syncs.

    Queries ``users/{uid}/conversations`` using only the automatic single-field index
    ``imported == True`` and filters strictly in Python on ``imported is True``,
    ``source == 'limitless'``, and not ``sync_merged_into``. Does not write
    ``deleted_conversations`` tombstones so users can cleanly re-import.
    """
    client = firestore_client if firestore_client is not None else get_firestore_client()
    bounded_batch_size = max(1, min(int(batch_size), 500))
    coll_ref = client.collection('users').document(uid).collection(conversations_collection)
    query = coll_ref.where(filter=FieldFilter('imported', '==', True))

    full_delete_ids: List[str] = []
    batch_delete_refs: List[Any] = []
    batch_delete_ids: List[str] = []
    touched_folder_ids: set[str] = set()

    for doc in query.stream():
        raw: object = doc.to_dict()
        if not isinstance(raw, dict):
            continue
        if raw.get('imported') is not True or raw.get('source') != 'limitless' or raw.get('sync_merged_into'):
            continue
        cid = doc.id
        folder_id = raw.get('folder_id')
        if isinstance(folder_id, str) and folder_id:
            touched_folder_ids.add(folder_id)
        if _requires_full_conversation_delete(raw):
            full_delete_ids.append(cid)
        else:
            batch_delete_refs.append(doc.reference)
            batch_delete_ids.append(cid)

    for cid in full_delete_ids:
        delete_conversation(uid, cid)

    if batch_delete_refs:
        batch = client.batch()
        pending = 0
        for ref in batch_delete_refs:
            batch.delete(ref)
            pending += 1
            if pending >= bounded_batch_size:
                batch.commit()
                batch = client.batch()
                pending = 0
        if pending > 0:
            batch.commit()

    deleted_ids = [*full_delete_ids, *batch_delete_ids]
    if deleted_ids:
        for fid in sorted(touched_folder_ids):
            try:
                folders_db.update_folder_conversation_count(uid, fid, firestore_client=client)
            except Exception as exc:
                logger.warning(
                    'limitless delete folder count refresh failed uid=%s folder_id=%s error_class=%s',
                    uid,
                    fid,
                    type(exc).__name__,
                )
        invalidate_people_stats_cache(uid)

    return {
        'deleted_count': len(deleted_ids),
        'deleted_ids': deleted_ids,
        'batch_deleted_ids': batch_delete_ids,
        'full_deleted_ids': full_delete_ids,
    }


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read)
@with_photos(get_conversation_photos)
def get_conversations_by_id(
    uid,
    conversation_ids,
    include_discarded: bool = False,
    *,
    read_site: FirestoreReadSite = FirestoreReadSite.UNATTRIBUTED,
    include_recordings: bool = False,
):
    return _get_conversations_by_id(
        uid,
        conversation_ids,
        include_discarded=include_discarded,
        include_recordings=include_recordings,
        read_site=read_site,
    )


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read, read_budget_arg='read_budget')
def get_conversations_by_id_without_photos(
    uid,
    conversation_ids,
    include_discarded: bool = False,
    *,
    read_site: FirestoreReadSite = FirestoreReadSite.UNATTRIBUTED,
    include_recordings: bool = False,
    read_budget: Optional[ListReadBudget] = None,
    markers_asked_later: bool = False,
    verify_transcript: bool = False,
):
    rows = _get_conversations_by_id(
        uid,
        conversation_ids,
        include_discarded=include_discarded,
        include_recordings=include_recordings,
        read_site=read_site,
        read_budget=read_budget,
        markers_asked_later=markers_asked_later,
    )
    if not verify_transcript:
        return rows
    # Validate the same snapshot before display decoding can substitute an empty transcript.
    verified = []
    for row in rows:
        try:
            with transcript_multipart.use_document_budget(read_budget):
                segments = decode_transcript_segments_verified(
                    uid, row.get('transcript_segments', []), bool(row.get('transcript_segments_compressed'))
                )
        except (
            TranscriptSegmentsDecodeError,
            transcript_pointer.TranscriptBlobAbsent,
            transcript_pointer.TranscriptShredded,
        ):
            continue
        if all(isinstance(segment, dict) for segment in segments):
            row['transcript_segments'] = segments
            verified.append(row)
    return verified


def _get_conversations_by_id(
    uid,
    conversation_ids,
    include_discarded: bool = False,
    *,
    read_site: FirestoreReadSite = FirestoreReadSite.UNATTRIBUTED,
    include_recordings: bool = False,
    read_budget: Optional[ListReadBudget] = None,
    markers_asked_later: bool = False,
):
    """``markers_asked_later``: the caller drops deleted conversations itself, so their markers are not read twice."""
    user_ref = db.collection('users').document(uid)
    conversations_ref = user_ref.collection(conversations_collection)

    doc_refs = [conversations_ref.document(str(conversation_id)) for conversation_id in conversation_ids]
    docs = budgeted_get_all(db, doc_refs, read_budget)

    hits = 0
    misses = 0
    conversations_by_id = {}
    for doc in docs:
        if doc.exists:
            hits += 1
            data = doc.to_dict()
            if not is_visible_conversation(
                data, include_discarded=include_discarded, include_recordings=include_recordings
            ):
                continue
            data = SnapshotRow(data, doc)
            data['id'] = doc.id
            conversations_by_id[doc.id] = data
        else:
            misses += 1

    if hits:
        record_document_read(read_site, FirestoreReadOutcome.HIT, count=hits)
    if misses:
        record_document_read(read_site, FirestoreReadOutcome.MISS, count=misses)

    asked = [] if markers_asked_later else list(conversations_by_id)
    removed = conversation_markers.deleted_ids(uid, asked, client=db, budget=read_budget)
    return [
        conversations_by_id[str(conversation_id)]
        for conversation_id in conversation_ids
        if str(conversation_id) in conversations_by_id and str(conversation_id) not in removed
    ]


# **************************************
# ********* MIGRATION HELPERS **********
# **************************************


def get_conversations_to_migrate(uid: str, target_level: str) -> List[dict]:
    """
    Finds all conversations that are not at the target protection level by fetching all documents
    and filtering them in memory. This simplifies the code but may be less performant for
    users with a very large number of documents.
    """
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    rows = conversations_ref.select(['data_protection_level', 'visibility', 'deleted', *PAIRING_READ_FIELDS]).stream()

    to_migrate = []
    for doc in rows:
        doc_data = doc.to_dict()
        if not conversation_markers.changes_protection_level(doc_data):
            continue

        current_level = doc_data.get('data_protection_level', 'standard')
        if target_level != current_level:
            to_migrate.append({'id': doc.id, 'type': 'conversation'})

    return to_migrate


_PHOTO_MIGRATION_BATCH_BYTES = 8 * 1024 * 1024  # Firestore refuses a commit above 10 MiB.


def _migrate_photos_level(uid: str, conversation_ref: Any, target_level: str) -> None:
    batch = db.batch()
    batch_count = batch_bytes = 0
    for photo_doc in conversation_ref.collection('photos').select(['data_protection_level', 'base64']).stream():
        photo_data = photo_doc.to_dict()
        if photo_data.get('data_protection_level', 'standard') == target_level:
            continue
        update = prepare_photo_for_write(prepare_photo_for_read(photo_data, uid) or {}, uid, target_level)
        size = len(update.get('base64') or '')
        if batch_count >= 100 or (batch_count and batch_bytes + size > _PHOTO_MIGRATION_BATCH_BYTES):
            batch.commit()
            batch = db.batch()
            batch_count = batch_bytes = 0
        batch.update(photo_doc.reference, update)
        batch_count += 1
        batch_bytes += size
    if batch_count:
        batch.commit()


def migrate_conversations_level_batch(uid: str, conversation_ids: List[str], target_level: str):
    """
    Migrates each conversation atomically, after its photos: a failed photo leaves the
    conversation at its old level, so the next request picks both up again.
    """
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    doc_refs = [conversations_ref.document(conv_id) for conv_id in conversation_ids]
    doc_snapshots = db.get_all(
        doc_refs,
        field_paths=[
            'data_protection_level',
            'deleted',
            'visibility',
            *PAIRING_READ_FIELDS,
            'transcript_segments',
            'transcript_segments_compressed',
            'manual_speaker_assignments',
            'manual_speaker_assignments_compressed',
        ],
    )

    prior_ids = set()
    for doc_snapshot in doc_snapshots:
        if not doc_snapshot.exists:
            logger.warning(f"Conversation {doc_snapshot.id} not found, skipping.")
            continue

        @firestore.transactional
        def _migrate(transaction):
            current = doc_snapshot.reference.get(transaction=transaction).to_dict()
            if not current or not conversation_markers.changes_protection_level(current):
                return False
            # Priors can exist before a repair stamps the row. Collect IDs even on a same-target retry.
            prior_ids.add(doc_snapshot.id)
            prior_ids.update(current.get('sync_merged_from') or [])
            if current.get('data_protection_level', 'standard') == target_level:
                return False
            payload = {'data_protection_level': target_level}
            had_match_scores = match_scores.FIELD in current
            raw = current.get('transcript_segments')
            if transcript_multipart.is_multipart(raw):
                manifest = transcript_multipart.Manifest.parse(raw)
                live = transcript_part_retirement.live_ids(raw, cid=doc_snapshot.id)
                if not manifest.uses_encrypted_codec() or current.get(
                    transcript_part_retirement.TRACKED_FIELD
                ) != transcript_part_retirement.live_fingerprint(live):
                    raise transcript_multipart.InvalidMultipartTranscript(
                        'multipart transcript protection cannot be verified for migration'
                    )
            if 'transcript_segments' in current and not isinstance(current['transcript_segments'], dict):
                payload['transcript_segments'] = _decode_transcript_segments_strict(
                    uid, current['transcript_segments'], bool(current.get('transcript_segments_compressed'))
                )
            if match_scores.FIELD in current:
                _reveal_match_scores_for_read(current, uid)
                if match_scores.FIELD in current:
                    payload[match_scores.FIELD] = current[match_scores.FIELD]
            if OPEN_LOOP_EXTRACTIONS_FIELD in current:
                payload[OPEN_LOOP_EXTRACTIONS_FIELD] = decode_open_loop_extractions(
                    uid,
                    current[OPEN_LOOP_EXTRACTIONS_FIELD],
                    bool(current.get(OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD)),
                )
            if 'user_corrections' in current:
                _reveal_user_corrections_for_read(current, uid)
                payload['user_corrections'] = current['user_corrections']
            if 'manual_speaker_assignments' in current:
                payload['manual_speaker_assignments'] = decode_manual_speaker_assignments(
                    uid,
                    current['manual_speaker_assignments'],
                    bool(current.get('manual_speaker_assignments_compressed')),
                )
            prepared = _prepare_conversation_for_write(
                payload,
                uid,
                target_level,
                preserve_transcript_identity=bool(current.get('has_transcript_corrections')),
                conversation_id=doc_snapshot.reference.id,
                conversation_state=current,
            )
            guard_match_score_size(prepared, current, getattr(doc_snapshot.reference, 'path', None))
            if had_match_scores and match_scores.FIELD not in prepared:
                # Failed re-encryption must not retain a standard blob after
                # the document switches to enhanced protection.
                prepared[match_scores.FIELD] = firestore.DELETE_FIELD
            if 'manual_speaker_assignments' in payload and not payload['manual_speaker_assignments']:
                prepared['manual_speaker_assignments'] = firestore.DELETE_FIELD
                prepared['manual_speaker_assignments_compressed'] = firestore.DELETE_FIELD
            transaction.update(doc_snapshot.reference, prepared)
            return True

        if conversation_markers.changes_protection_level(doc_snapshot.to_dict() or {}):
            _migrate_photos_level(uid, doc_snapshot.reference, target_level)
        if run_preloaded_transactional(db, _migrate):
            # Photos stored between the first pass and the conversation's change of level.
            _migrate_photos_level(uid, doc_snapshot.reference, target_level)

    if prior_ids:
        # After rows and photos: a live re-derive's undo copies stored at another level are emptied.
        conversations_v3_backfill_runs.purge_conversation_priors(
            uid, sorted(prior_ids), 'protection', firestore_client=db, keep_level=target_level
        )


# **************************************
# ********** STATUS *************
# **************************************


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read)
@with_photos(get_conversation_photos)
def get_in_progress_conversation(uid: str):
    user_ref = db.collection('users').document(uid)
    conversations_ref = user_ref.collection(conversations_collection).where(
        filter=FieldFilter('status', '==', 'in_progress')
    )
    conversations_ref = conversations_ref.order_by('created_at', direction=firestore.Query.DESCENDING).limit(8)
    docs = [document_data_with_revision(doc) for doc in conversations_ref.stream()]
    conversations = [
        conversation
        for conversation in docs
        if conversation and not conversation.get('v3_derived') and not is_soft_deleted(conversation)
    ]
    conversation = conversations[0] if conversations else None
    return conversation


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read)
# No @with_photos: the only caller (listen process_pending) uses row ids, so a photos query per row was waste.
def get_processing_conversations(uid: str):
    user_ref = db.collection('users').document(uid)
    conversations_ref = user_ref.collection(conversations_collection).where(
        filter=FieldFilter('status', '==', 'processing')
    )
    conversations = [doc.to_dict() for doc in conversations_ref.stream()]
    # Exclude lazy-deferred conversations: they intentionally sit in `processing` (no LLM summary
    # yet) until the user opens them, where they're enriched on demand. They must NOT be swept
    # back to pusher for background processing — that would defeat the freemium cost saving.
    conversations = [
        c for c in conversations if not c.get('v3_derived') and not c.get('deferred') and not is_soft_deleted(c)
    ]
    return conversations


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read)
def get_conversations_finished_after(
    uid: str,
    *,
    status: str,
    finished_after: datetime,
    limit: int = 25,
    include_hidden: bool = False,
    firestore_client=None,
) -> List[Dict[str, Any]]:
    """Conversations in ``status`` whose last activity is at or after ``finished_after``.

    Duplicate-capture detection (#3244) asks for the captures that were still
    running when this recording started; ordering by the activity clock keeps
    the bounded page on the rows nearest that start. Later rows may also
    overlap; the caller reports saturation. Photos are not loaded.
    """
    client = firestore_client or get_firestore_client()
    user_ref = client.collection('users').document(uid)
    conversations_ref = (
        CONVERSATIONS_BY_STATUS_FINISHED_AFTER_QUERY.build(
            user_ref.collection(conversations_collection),
            {'status': status, 'finished_after': finished_after},
            field_filter_factory=FieldFilter,
        )
        .order_by('finished_at', direction=firestore.Query.ASCENDING)
        .limit(limit)
    )
    conversations: List[Dict[str, Any]] = []
    for doc in conversations_ref.stream():
        data = doc.to_dict()
        if data and (include_hidden or not is_soft_deleted(data)):
            conversations.append({**data, 'id': doc.id} if include_hidden else data)
    return conversations


def get_conversation_for_capture_check(uid: str, conversation_id: str, *, firestore_client=None):
    """Decrypted conversation plus the fingerprint of the stored transcript, from one snapshot.

    Capture grouping confirms shared speech on the decrypted text, then fences
    its transaction on the fingerprint so a transcript that changed in between
    cannot be grouped on stale evidence. Returns ``(None, None)`` when absent.
    """
    client = firestore_client or get_firestore_client()
    user_ref = client.collection('users').document(uid)
    snapshot = user_ref.collection(conversations_collection).document(conversation_id).get()
    raw = snapshot.to_dict() if getattr(snapshot, 'exists', False) else None
    if not raw or is_soft_deleted(raw):
        return None, None
    return prepare_conversation_for_read(raw, uid), transcript_fingerprint(raw)


def link_duplicate_capture(uid: str, primary: Any, secondary: Any, overlap: dict, *, firestore_client=None) -> bool:
    """Add a hint only while both completed capture snapshots still match.

    Read both documents before writing; deletion, discard, or capture-window
    changes after discovery fence the link. Never alter lifecycle or content.
    """
    client = firestore_client or get_firestore_client()
    collection = client.collection('users').document(uid).collection(conversations_collection)
    primary_ref = collection.document(primary.conversation_id)
    secondary_ref = collection.document(secondary.conversation_id)

    @firestore.transactional
    def link(transaction):
        primary_row = primary_ref.get(transaction=transaction).to_dict()
        secondary_row = secondary_ref.get(transaction=transaction).to_dict()
        for row, expected in ((primary_row, primary), (secondary_row, secondary)):
            if (
                not row
                or any(row.get(field) for field in ('discarded', 'deleted', 'deferred'))
                or row.get('status') != 'completed'
            ):
                return False
            compared = lifecycle_clocks.overlap_fields(uid, row)
            if any(
                compared.get(field) != getattr(expected, field) for field in ('started_at', 'finished_at', 'source')
            ):
                return False
        external_data = dict(secondary_row.get('external_data') or {})
        if external_data.get('duplicate_capture_of') or (primary_row.get('external_data') or {}).get(
            'duplicate_capture_of'
        ):
            return False
        external_data.update(
            duplicate_capture_of=primary.conversation_id,
            cross_device_duplicate={**overlap, 'primary_conversation_id': primary.conversation_id},
        )
        transaction.update(secondary_ref, {'external_data': external_data})
        return True

    return run_transactional(client, link)


def transition_conversation_status(uid: str, conversation_id: str, status: str):
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.STATUS_TRANSITION):
        conversation_ref.update({'status': status})
    if status != 'in_progress':
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=db)
    invalidate_people_stats_cache(uid)


# Backend-only conversation classification; job/API terminal_outcome is separate.
TERMINAL_FAILURE_FAMILIES = frozenset({'dead_letter', 'byok_abandoned', 'oversized', 'orphan_swept', 'deferred_retry'})
TERMINAL_CLAIM_REFUSALS = Counter(
    'omi_conversation_terminal_claim_refusals_total',
    'Committed processor content merges whose lifecycle status change was refused',
    ['family', 'reason'],
    registry=None,
)
_TERMINAL_CLAIM_METRIC_LOCK = Lock()
_terminal_claim_metric_registered = False


def _record_terminal_claim_refusal(family: str, reason: str) -> None:
    global _terminal_claim_metric_registered
    with _TERMINAL_CLAIM_METRIC_LOCK:
        if not _terminal_claim_metric_registered:
            REGISTRY.register(TERMINAL_CLAIM_REFUSALS)
            _terminal_claim_metric_registered = True
    TERMINAL_CLAIM_REFUSALS.labels(
        family=family,
        reason=(
            'terminal_failure'
            if reason == 'terminal_failure'
            else 'completed_status_regression' if reason == 'completed_status_regression' else 'unknown'
        ),
    ).inc()


def _conversation_claim_matches(current, expected_status, expected_fields=None, *, allow_discarded=False):
    if not python_owns_finalization(current):
        return False
    if (current.get('discarded') and not allow_discarded) or current.get('status') != expected_status:
        return False
    return not any(
        (bool(current.get(k)) if isinstance(v, bool) else current.get(k)) != v
        for k, v in (expected_fields or {}).items()
    )


def _settle_discarded_finalization_projection(current: Mapping[str, Any], updates: dict) -> None:
    if (
        updates.get('status') == ConversationStatus.completed
        and updates.get('discarded', current.get('discarded')) is True
        and current.get('finalization_status') in ('queued', 'leased')
        and updates.get('finalization_status', current.get('finalization_status')) in ('queued', 'leased')
        and (job_id := current.get('finalization_job_id'))
        and updates.get('finalization_job_id', job_id) == job_id
        and updates.get('finalization_revision', current.get('finalization_revision'))
        == current.get('finalization_revision')
    ):
        # A confirmed discard settles the row's capture projection. A separate
        # worker still owns the bound job and decides its immutable receipt.
        updates['finalization_status'] = 'completed'


def claim_conversation_status_in_txn(
    current: Mapping[str, Any],
    *,
    expected_status: str | None,
    claimed_status: str,
    extra_updates: Mapping[str, Any] | None = None,
    expected_fields: Mapping[str, Any] | None = None,
    allow_discarded: bool = False,
    terminal_family: str | None = None,
    terminal_family_at: datetime | None = None,
) -> dict | None:
    """Pure claim decision for a snapshot read by the caller's transaction.

    No reads, writes, metrics or hooks. The caller binds client projections to
    this snapshot before passing extra_updates, restores any quiet-check debt,
    then writes the returned patch. None is CAS refusal. A supplied timestamp
    keeps clock reads outside the core as well.
    """
    if not _conversation_claim_matches(current, expected_status, expected_fields, allow_discarded=allow_discarded):
        return None
    if claimed_status == ConversationStatus.completed and current.get(v3_policy.END_RECORD):
        return None
    updates = {'status': claimed_status}
    if extra_updates:
        updates.update(extra_updates)
    if claimed_status == ConversationStatus.completed:
        from utils.conversations.terminal_relevance import terminal_decision

        updates['relevance_decision'] = terminal_decision({**current, **updates}, path='lifecycle_terminal')
        if terminal_family is not None:
            if terminal_family_at is None:
                raise ValueError('terminal family requires its claim timestamp')
            updates['terminal_family'] = terminal_family
            updates['terminal_family_at'] = terminal_family_at
        _settle_discarded_finalization_projection(current, updates)
    return updates


def claim_conversation_status(
    uid: str,
    conversation_id: str,
    expected_status: ConversationStatus,
    claimed_status: ConversationStatus,
    extra_updates: Optional[Dict[str, Any]] = None,
    *,
    expected_fields: Optional[Dict[str, Any]] = None,
    allow_discarded: bool = False,
) -> bool:
    """CAS the status and optional privacy/job-generation guards.

    Projection updates bind to this transaction's stored transcript. A stale
    hash-bound projection is dropped without failing the status claim.
    """
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)

    @track_queue_transaction(firestore.transactional)
    def _claim(transaction):
        snapshot = conversation_ref.get(transaction=transaction)
        if not snapshot.exists:
            raise NotFound(f'Conversation {conversation_id} not found')
        current = snapshot.to_dict() or {}
        if not _conversation_claim_matches(
            current, expected_status.value, expected_fields, allow_discarded=allow_discarded
        ):
            return False
        bound_updates = None
        if extra_updates:
            # Digest check against THIS snapshot, after the CAS guards and before
            # any quiet-check write. Correction reads cannot follow txn writes.
            corrections = None
            if current.get('has_transcript_corrections'):
                from utils.agent_capabilities.transcripts import load_entries

                corrections = load_entries(uid, conversation_id, firestore_client=db, transaction=transaction)
            bound_updates = extra_updates_with_bound_client_processing(
                uid, current, extra_updates, transcript_corrections=corrections
            )
            # Inline Finish took its first snapshot before admission. Report
            # the revision actually claimed so it can detect intervening speech.
            report = extra_updates.get(CLIENT_PROCESSING_BIND_REPORT_KEY)
            if isinstance(report, dict) and 'source_updated_at' in report:
                version = firestore_revision_datetime(getattr(snapshot, 'update_time', None))
                report['source_changed'] = version is None or version != report['source_updated_at']
        family_enabled = terminal_settled.serving(uid)
        end_repair = end_record_repair(uid, current) if claimed_status == ConversationStatus.completed else {}
        if end_repair is None:
            return False
        updates = claim_conversation_status_in_txn(
            current | end_repair,
            expected_status=expected_status.value,
            claimed_status=claimed_status.value,
            extra_updates=bound_updates,
            expected_fields=expected_fields,
            allow_discarded=allow_discarded,
            terminal_family='success' if family_enabled else None,
            terminal_family_at=datetime.now(timezone.utc) if family_enabled else None,
        )
        if updates is None:
            return False
        if expected_status == ConversationStatus.processing and claimed_status == ConversationStatus.in_progress:
            restore_quiet_check_in_transaction(transaction, db, uid, conversation_id, current | updates)
        if claimed_status == ConversationStatus.completed:
            from utils.conversations.terminal_relevance import stamp_terminal_decision

            # Preserve the existing relevance metric outside the pure core.
            result = {**current, 'status': claimed_status.value, **(bound_updates or {})}
            stamp_terminal_decision(result, path='lifecycle_terminal')
        transaction.update(conversation_ref, updates | end_repair)
        return True

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.STATUS_TRANSITION):
        claimed = run_transactional(db, _claim)
    if claimed:
        if claimed_status != ConversationStatus.in_progress:
            stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=db)
        invalidate_people_stats_cache(uid)
        if serving_for('LIFECYCLE_V2_MODE', uid):
            _sync_conversation_search_index(uid, conversation_id)
    return claimed


def set_conversation_as_discarded(uid: str, conversation_id: str):
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.DISCARD):
        conversation_ref.update({'discarded': True, 'sync_relevance_user_kept': False})
    stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=db)
    invalidate_people_stats_cache(uid)
    _sync_conversation_search_index(uid, conversation_id)


def rule_discard_outcome(
    uid: str,
    conversation_id: str,
    relevance_decision: dict,
    *,
    expected_sync_content_revision: Optional[int] = None,
) -> str:
    """Hide a row the relevance rules settled after the fact (backfill).

    Transactional so it never overrides what happened since the scan: a
    deleted, user-restored or revised row is ``refused``. A row that is already
    stored hidden is ``already_discarded``: that state is what the caller wanted,
    but nothing changed, so no cache or index side effect runs. Only a write
    returns ``discarded``. A pending or Go-owned row returns
    ``finalization_owned_elsewhere``.
    """
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)

    @firestore.transactional
    def _discard(transaction):
        snapshot = conversation_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return 'refused'
        current = snapshot.to_dict() or {}
        if is_soft_deleted(current):
            return 'refused'
        if not python_owns_finalization(current):
            return FINALIZATION_OWNER_REFUSAL
        if current.get('discarded'):
            return 'already_discarded'
        status = getattr(current.get('status'), 'value', current.get('status'))
        if status != 'completed' or is_user_curated(current):
            return 'refused'
        if (
            expected_sync_content_revision is not None
            and current.get('sync_content_revision') != expected_sync_content_revision
        ):
            return 'refused'
        transaction.update(conversation_ref, {'discarded': True, 'relevance_decision': relevance_decision})
        return 'discarded'

    outcome = run_transactional(db, _discard)
    if outcome in {'discarded', 'already_discarded'}:
        stop_quiet_check_for_conversation(uid, conversation_id, firestore_client=db)
    if outcome == 'discarded':
        invalidate_people_stats_cache(uid)
        _sync_conversation_search_index(uid, conversation_id)
    return outcome


def discard_by_relevance(
    uid: str,
    conversation_id: str,
    relevance_decision: dict,
    *,
    expected_sync_content_revision: Optional[int] = None,
) -> bool:
    """True only when this call hid the row; see ``rule_discard_outcome``."""
    return (
        rule_discard_outcome(
            uid,
            conversation_id,
            relevance_decision,
            expected_sync_content_revision=expected_sync_content_revision,
        )
        == 'discarded'
    )


@overload
def restore_conversation_from_discarded(
    uid: str, conversation_id: str, *, return_snapshot: Literal[True]
) -> Optional[dict]: ...


@overload
def restore_conversation_from_discarded(
    uid: str, conversation_id: str, *, return_snapshot: Literal[False] = ...
) -> bool: ...


def restore_conversation_from_discarded(uid: str, conversation_id: str, *, return_snapshot: bool = False):
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)

    @track_queue_transaction(firestore.transactional)
    def _restore(transaction):
        snapshot = conversation_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return False
        current = snapshot.to_dict() or {}
        if is_soft_deleted(current):
            # Redirect tombstones reuse discarded=True for the indexed hide.
            # Restoring them would put a merged-away donor back on lists.
            return False
        # A restore is the user's verdict and outranks every later relevance
        # assessment (sync appends reassess the whole recording). Legacy review
        # rows are also hidden by the read predicate, so they flip to keep.
        updates = {'discarded': False, 'sync_relevance_user_kept': True}
        if current.get('sync_relevance') == 'review':
            updates['sync_relevance'] = 'keep'
        relevance_decision = current.get('relevance_decision')
        if (
            current.get('discarded')
            and isinstance(relevance_decision, Mapping)
            and relevance_decision.get('verdict') == 'discard'
            and relevance_decision.get('decided_by') == 'jev'
        ):
            # Restored-from-Jev stays countable after reassessment replaces
            # relevance_decision; the marker is written once and never cleared.
            updates['jev_discard_restored'] = True
        # Only metadata: the existing tombstone fence and user restore state
        # remain authoritative. Legacy restores must carry the user's verdict.
        from utils.conversations.terminal_relevance import stamp_terminal_decision

        restored = {**current, **updates}
        stamp_terminal_decision(restored, path='user_restore')
        updates['relevance_decision'] = restored['relevance_decision']
        due = summary_delivery.rearm_after_refusal_clear(current, restored)
        if due is not None:
            updates['summary_due_at'] = restored['summary_due_at'] = due
        stage_conversation_flow(transaction, current, updates)
        transaction.update(conversation_ref, updates)
        return restored

    with bump_conversation_epoch(uid, conversation_id, writer=EpochWriter.DISCARD):
        restored = run_transactional(db, _restore)
    if restored:
        invalidate_people_stats_cache(uid)
        _sync_conversation_search_index(uid, conversation_id)
    return restored if return_snapshot else bool(restored)


# *********************************
# ********** CALENDAR *************
# *********************************


def has_created_calendar_events(structured: object) -> bool:
    """Historical calendar confirmations can predate the owner revision marker."""
    events = structured.get('events') if isinstance(structured, dict) else None
    return isinstance(events, list) and any(
        isinstance(event, dict) and event.get('created') is True for event in events
    )


def update_conversation_events(uid: str, conversation_id: str, events: List[dict]):
    update_conversation(uid, conversation_id, {'structured.events': events, EVENTS_EDIT_REVISION: uuid.uuid4().hex})


# *********************************
# ******** ACTION ITEMS ***********
# *********************************


def update_conversation_action_items(uid: str, conversation_id: str, action_items: List[dict]):
    update_conversation(
        uid,
        conversation_id,
        {'structured.action_items': action_items, ACTION_ITEMS_EDIT_REVISION: uuid.uuid4().hex},
    )


@after_write('conversations')
def set_task_completion_on_action_items(
    uid: str, conversation_id: str, task_id: str, description: Any, completed: bool
) -> bool:
    """Set ``completed`` on the rows that are one standalone task's copy; True when a row changed.

    The read and the write are one transaction, so two tasks of one conversation completed at
    the same moment each change their own row of the latest list, never a stale copy of it.
    Product conversations only: a recording row or a tombstone is never written.
    """
    conversation_ref = (
        db.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    )

    @firestore.transactional
    def _set(transaction) -> bool:
        raw = conversation_ref.get(transaction=transaction).to_dict() or {}
        if not raw or raw.get('recording') or is_soft_deleted(raw) or is_pre_pairing_quarantined(raw):
            return False
        stored = (raw.get('structured') or {}).get('action_items')
        rows = copy.deepcopy(stored) if isinstance(stored, list) else []
        changed = False
        for row in rows:
            if not isinstance(row, dict):
                continue
            # A row linked to one task follows only that task; an unlinked row follows its wording.
            linked = row.get('target_task_id')
            same = linked == task_id if linked else row.get('description') == description
            if same and bool(row.get('completed')) != completed:
                row['completed'] = completed
                row['completed_at'] = datetime.now(timezone.utc) if completed else None
                changed = True
        if changed:
            transaction.update(
                conversation_ref, {'structured.action_items': rows, ACTION_ITEMS_EDIT_REVISION: uuid.uuid4().hex}
            )
        return changed

    changed = run_transactional(db, _set)
    if changed:
        invalidate_people_stats_cache(uid)
        _sync_conversation_search_index(uid, conversation_id)
    return changed


# ******************************
# ********** OTHER *************
# ******************************


def update_conversation_finished_at(uid: str, conversation_id: str, finished_at: datetime):
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    conversation_ref.update({'finished_at': finished_at, **lifecycle_clocks.activity_updates(uid, {}, finished_at)})
    invalidate_people_stats_cache(uid)
    # refactor: superseded by status-change indexing when LIFECYCLE_V2_MODE=serve
    if not serving_for('LIFECYCLE_V2_MODE', uid):
        _sync_conversation_search_index(uid, conversation_id)


def clear_client_processing(payload: Dict[str, Any]) -> None:
    """Stamp an explicit projection clear onto an already-prepared write.

    Distinct from omitting the key (generic persist: leave a stored projection)
    and from writing ``None`` (stripped so a merge cannot clobber a newer write).
    A transcript-text or attribution mutation is the genuine-clear path: the
    stored projection described a transcript that no longer exists. Applied
    after ``_prepare_conversation_for_write`` so the Firestore sentinel is not
    copied through that helper. ``DELETE_FIELD`` on an absent key is a no-op.
    """
    for field in PROJECTION_FAMILY_FIELDS:
        payload[field] = firestore.DELETE_FIELD


def summary_source_reference_invalidations(structured: Any, segment_id: str) -> Dict[str, Any]:
    """Return structured fields whose evidence includes an edited segment.

    Structured summaries remain user-visible after a transcript edit, so this
    deliberately preserves every item's content and metadata. Clearing the
    complete reference list for an affected item avoids presenting a partial
    set of IDs as authoritative for text that has changed. The returned paths
    are suitable for merging into the same Firestore transaction payload.
    """
    if not isinstance(structured, dict):
        return {}

    invalidations: Dict[str, Any] = {}
    for field in ('sections', 'action_items'):
        items = structured.get(field)
        if not isinstance(items, list):
            continue

        copied_items = copy.deepcopy(items)
        changed = False
        for item in copied_items:
            if not isinstance(item, dict):
                continue
            references = item.get('source_segment_ids')
            if isinstance(references, (list, tuple, set)) and segment_id in references:
                item['source_segment_ids'] = []
                changed = True
        if changed:
            invalidations[f'structured.{field}'] = copied_items

    claims = structured.get('note_claims')
    if isinstance(claims, list):
        kept = [claim for claim in claims if not claim_references_segment(claim, segment_id)]
        if len(kept) != len(claims):
            invalidations['structured.note_claims'] = kept

    return invalidations


def _projection_digest(candidate: Any) -> Any:
    if isinstance(candidate, Mapping):
        return candidate.get('transcript_sha256')
    return getattr(candidate, 'transcript_sha256', None)


def _log_unbound_projection(reason: str, candidate: Any) -> None:
    """Content-free reject. Provenance is never logged here; the route already
    warned on the pre-check. A lost race (T1 verified, T2 stored) is not a
    request error — the conversation still finalizes without the projection.
    """
    del candidate
    logger.warning('client_processing rejected reason=%s', reason)


# Out-parameter the transactional bind fills. Survives a shallow ``dict()``
# copy of extra_updates (lifecycle.admit_processing) and is never persisted:
# extra_updates_with_bound_client_processing pops it before returning the
# write payload. The string is duplicated in routers/conversations.py because
# that module loads under a stubbed database.conversations in isolation tests.
CLIENT_PROCESSING_BIND_REPORT_KEY = '_client_processing_bind_report'


class BoundExtraUpdates(dict):
    """Write payload plus whether a submitted projection survived this bind.

    Callers that treat the return as a plain dict keep working. ``submitted_projection_bound``
    is an attribute, not a Firestore key.
    """

    submitted_projection_bound: bool

    def __init__(self, mapping: Mapping[str, Any], *, submitted_projection_bound: bool) -> None:
        super().__init__(mapping)
        self.submitted_projection_bound = submitted_projection_bound


def _is_unbound_projection_field_path(key: str) -> bool:
    """True when ``key`` writes under a projection root by any spelling but its plain name.

    Firestore parses an update key as a field path, so a projection is not
    only reachable as the exact name ``client_processing``. ``a.b`` is a
    nested write, and a backtick-quoted segment is the same field spelled
    differently: a quoted projection root, alone or followed by .structure.title,
    resolves to the protected root while looking nothing like it to a string
    comparison.
    Parse with Firestore's own parser and accept only the plain exact name,
    which is what the digest bind operates on.

    A key Firestore itself cannot parse is left alone: it is not a path to
    anything, and the write rejects it.
    """
    # Imported here, not at module scope: several suites stub google.cloud.firestore_v1
    # with a plain module, which makes a top-level submodule import fail at collection.
    from google.cloud.firestore_v1.field_path import FieldPath

    try:
        parts = FieldPath.from_string(key).parts
    except (ValueError, TypeError, KeyError):
        return False
    if not parts or parts[0] not in PROJECTION_FAMILY_FIELDS:
        return False
    return len(parts) > 1 or key != parts[0]


def _stamp_bind_report(report: Any, bound: bool) -> None:
    if isinstance(report, dict):
        report['submitted_projection_bound'] = bound


def extra_updates_with_bound_client_processing(
    uid: str,
    current: Mapping[str, Any],
    extra_updates: Mapping[str, Any] | None,
    *,
    transcript_corrections: list[dict] | None = None,
) -> BoundExtraUpdates:
    """Copy ``extra_updates``, dropping any projection that does not bind to ``current``.

    The digest is over the stored transcript as this transaction sees it.
    Decode is strict: the permissive read decoder maps an undecryptable blob
    to ``[]``, whose digest is a public constant any client can send. Binding
    is not a read path — if the snapshot cannot be decoded, the projection is
    dropped and every other field is left for the caller to commit. A
    successfully decoded empty list still binds to the empty-transcript
    digest. Non-canonical stored identity (``transcript_sha256_for_binding``
    is None) and digest mismatch also drop the projection. A drop is never a
    request error; the conversation still finalizes.

    Returns a dict whose ``submitted_projection_bound`` attribute is True only
    when a submitted projection field survived. If ``extra_updates`` carries
    ``CLIENT_PROCESSING_BIND_REPORT_KEY``, that nested report is filled with
    the same answer and the key is omitted from the write payload.
    """
    updates = dict(extra_updates or {})
    report = updates.pop(CLIENT_PROCESSING_BIND_REPORT_KEY, None)
    # Every write under a projection root goes through the digest bind or not
    # at all. See ``_is_unbound_projection_field_path``.
    for key in [key for key in updates if _is_unbound_projection_field_path(key)]:
        _log_unbound_projection('projection_field_path', updates.pop(key))
    if not any(field in updates for field in PROJECTION_FAMILY_FIELDS):
        _stamp_bind_report(report, False)
        return BoundExtraUpdates(updates, submitted_projection_bound=False)
    try:
        segments = _decode_transcript_segments_strict(
            uid,
            current.get('transcript_segments'),
            bool(current.get('transcript_segments_compressed')),
        )
        if current.get('has_transcript_corrections'):
            from utils.agent_capabilities.transcripts import apply_entries

            if transcript_corrections is None:
                raise ValueError('Transcript corrections must be read in the binding transaction')
            segments = apply_entries(segments, transcript_corrections)
    except (
        json.JSONDecodeError,
        TypeError,
        zlib.error,
        ValueError,
        RecursionError,
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
    ):
        for field in PROJECTION_FAMILY_FIELDS:
            if field not in updates:
                continue
            _log_unbound_projection('transcript_undecodable', updates[field])
            updates.pop(field, None)
        _stamp_bind_report(report, False)
        return BoundExtraUpdates(updates, submitted_projection_bound=False)
    expected = transcript_sha256_for_binding(segments)
    for field in PROJECTION_FAMILY_FIELDS:
        if field not in updates:
            continue
        candidate = updates[field]
        if expected is None:
            _log_unbound_projection('stored_transcript_not_canonical', candidate)
            updates.pop(field, None)
            continue
        digest = _projection_digest(candidate)
        if not isinstance(digest, str) or digest != expected:
            _log_unbound_projection('hash_mismatch', candidate)
            updates.pop(field, None)
    bound = any(field in updates for field in PROJECTION_FAMILY_FIELDS)
    _stamp_bind_report(report, bound)
    return BoundExtraUpdates(updates, submitted_projection_bound=bound)


def bind_client_processing(
    uid: str,
    conversation_id: str,
    mutation: Mapping[str, Any],
    *,
    firestore_client: Any = None,
) -> bool:
    """Write a projection iff it binds to the stored transcript in this transaction.

    ``mutation`` is the ingress payload from ``client_processing_mutation``.
    The digest comparison uses the transactional snapshot, not a route-level
    read. Mismatch, non-canonical stored identity, or a missing row: return
    False without writing. Never raises for a lost race.
    """
    client = firestore_client if firestore_client is not None else db
    doc_ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)

    @firestore.transactional
    def _bind(transaction) -> bool:
        snapshot = doc_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return False
        current = snapshot.to_dict() or {}
        corrections = None
        if current.get('has_transcript_corrections'):
            from utils.agent_capabilities.transcripts import load_entries

            try:
                corrections = load_entries(uid, conversation_id, firestore_client=client, transaction=transaction)
            except ValueError:
                return False
        bound_updates = extra_updates_with_bound_client_processing(
            uid, current, mutation, transcript_corrections=corrections
        )
        if not any(field in bound_updates for field in PROJECTION_FAMILY_FIELDS):
            return False
        transaction.update(doc_ref, bound_updates)
        return True

    return run_preloaded_transactional(client, _bind)


def assign_conversation_speaker(
    uid: str,
    conversation_id: str,
    *,
    person_id=None,
    is_user=False,
    segment_ids=None,
    speaker_id=None,
    segment_index=None,
    use_for_speech_training=True,
    evidence_source=SOURCE_MANUAL,
    firestore_client=None,
    rejection=None,
    owner_segment_ids=None,
    time_range=None,
    segment_only=False,
    owner_confirmation=None,
    expected_voices=None,
    decided_at=None,
    recording_voice_defaults=False,
    person_to_create=None,
    live_capture=False,
):
    """Commit the manual edit, provenance, label evidence and invalidation in one transaction.

    ``live_capture`` admits a raw recording that is still in progress (``speaker_assignment_access``).
    """
    from database import recording_speakers as recording_decisions
    from database import speaker_assignment_access as access
    from database import speaker_assignment_effects as effects
    from database.speaker_learning_jobs import extract_learning_receipt_markers

    validate_assignment_range(time_range)
    rejection = normalize_rejection(rejection)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    collection = user_ref.collection(conversations_collection)

    def assign(transaction, bookkeeping):
        if not (source := collection.document(conversation_id).get(transaction=transaction).to_dict()):
            raise LookupError('Conversation not found')
        if owner_confirmation is not None and source.get('deleted'):
            raise LookupError('Owner question conversation changed')
        source_segments = None
        selected_segment_ids, selected_speaker_id, selected_segment_index = segment_ids, speaker_id, segment_index
        current_id, raw, seen = conversation_id, source, set()
        while raw.get('deleted') and raw.get('sync_merged_into'):
            if current_id in seen or len(seen) >= 16:
                raise LookupError('Conversation not found')
            seen.add(current_id)
            if source_segments is None:
                source_segments = _decode_transcript_segments_strict(
                    uid, source.get('transcript_segments', []), bool(source.get('transcript_segments_compressed'))
                )
            current_id = raw['sync_merged_into']
            if not (raw := collection.document(current_id).get(transaction=transaction).to_dict()):
                raise LookupError('Conversation not found')
        if raw.get('deleted') or is_pre_pairing_quarantined(raw):
            raise LookupError('Conversation not found')
        access.require_assignable(transaction, user_ref, current_id, raw, live_capture=live_capture)
        ref = collection.document(current_id)
        if raw.get('is_locked'):
            raise PermissionError('Conversation is locked')
        # Bridge donors use stable segment IDs, never reassigned speaker numbers.
        if source_segments is not None:
            selected_segment_ids = donor_selected_ids(
                source_segments,
                segment_ids=segment_ids,
                speaker_id=speaker_id,
                segment_index=segment_index,
                strict_speaker=rejection is not None,
                time_range=time_range,
            )
            selected_speaker_id = selected_segment_index = None
        current = copy.deepcopy(raw)
        _reveal_user_corrections_for_read(current, uid)
        current['id'] = current_id
        current['transcript_segments'] = _decode_transcript_segments_strict(
            uid, raw.get('transcript_segments', []), bool(raw.get('transcript_segments_compressed'))
        )
        current['manual_speaker_assignments'] = decode_manual_speaker_assignments(
            uid, raw.get('manual_speaker_assignments'), bool(raw.get('manual_speaker_assignments_compressed'))
        )
        readable = access.readable_line_ids(uid, current)
        # The teaching job reads the recording again and joins its lines, so a deleted part would teach too.
        train = use_for_speech_training and readable is None
        owner_updates = effects.owner_confirmation_updates(
            current,
            owner_confirmation,
            segment_only,
            selected_speaker_id,
            owner_segment_ids,
            selected_segment_ids,
            is_user,
        )
        recording_decisions.validate_selection(current, expected_voices)
        if recording_decisions.same_assignment(
            transaction,
            client,
            uid,
            current,
            expected_voices,
            (person_id, is_user, train, recording_voice_defaults),
        ):
            return access.drop_unreadable(readable, current), [], [], []
        before = copy.deepcopy(current['transcript_segments'])
        if source_segments is not None:
            before_ids = {s.get('id') for s in before}
            if not selected_segment_ids or any(sid not in before_ids for sid in selected_segment_ids):
                raise ValueError('Selected speaker is no longer in the merged conversation')
        segments, receipt, resolved, previous = manual_assignment(
            current,
            person_id=person_id,
            is_user=is_user,
            segment_ids=selected_segment_ids,
            speaker_id=selected_speaker_id,
            segment_index=selected_segment_index,
            use_for_speech_training=train,
            rejection=rejection,
            time_range=time_range if source_segments is None else None,
            segment_only=segment_only or time_range is not None,
        )
        resolved = access.keep_readable(readable, resolved)
        decision_writes = recording_decisions.prepare_assignment(
            transaction,
            client,
            uid,
            current,
            segments,
            receipt,
            expected_voices,
            decided_at,
            recording_voice_defaults,
        )
        level = raw.get('data_protection_level', 'standard')
        payload = _prepare_conversation_for_write(
            {'transcript_segments': segments, **owner_updates},
            uid,
            level,
            preserve_transcript_identity=bool(raw.get('has_transcript_corrections')),
            conversation_id=current_id,
            conversation_state=raw,
            allow_offload=not transcript_multipart.is_multipart(raw.get('transcript_segments')),
        )
        replacement = transcript_part_retirement.plan_replacement(
            transaction, ref, uid, raw, segments, payload, firestore_client=client
        )
        removed, relabeled = effects.persist_assignment_effects(
            transaction,
            user_ref,
            uid,
            current_id,
            before,
            segments,
            receipt,
            resolved,
            previous,
            person_id=person_id,
            is_user=is_user,
            use_for_speech_training=train,
            evidence_source=evidence_source,
            rejection=rejection,
            donor_ids=(current_id, *seen),
            bookkeeping=bookkeeping,
            owner_segment_ids=owner_segment_ids,
            person_to_create=person_to_create,
        )
        extract_learning_receipt_markers(receipt, current)
        # Effects add durable label evidence to the receipt after the multipart reads.
        payload.update(_prepare_conversation_for_write({'manual_speaker_assignments': receipt}, uid, level))
        clear_client_processing(payload)
        guard_match_score_size(payload, raw, getattr(ref, 'path', None))
        current.update(owner_updates)
        if replacement is not None:
            replacement.stage(transaction, ref)
        transaction.update(ref, payload)
        for decision_ref, decision_payload in decision_writes:
            transaction.set(decision_ref, decision_payload)
        current.update(transcript_segments=segments, manual_speaker_assignments=receipt)
        if payload.get(match_scores.FIELD) is firestore.DELETE_FIELD:
            current.pop(match_scores.FIELD, None)
        for field in PROJECTION_FAMILY_FIELDS:
            current.pop(field, None)
        observed = effects.observed_previous_segments(before, segments, relabeled)
        return access.drop_unreadable(readable, current), resolved, removed, observed

    try:
        result = effects.run_assignment_transaction(client, assign, uid=uid)
    except (transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
        raise LookupError('Conversation not found') from None
    effects.record_assignment_commit(uid, result, logger)
    current = result[0]
    try:
        _reveal_match_scores_for_read(current, uid)
    except Exception:
        _drop_match_scores(current, 'malformed_doc')
    from database.recurring_voice_privacy import filter_segments

    filter_segments(uid, current.get('transcript_segments') or [], firestore_client=client)
    return result


def update_conversation_segments(
    uid: str,
    conversation_id: str,
    segments: List[dict],
    finished_at: datetime = None,
    data_protection_level: str = None,
    *,
    started_at: datetime = None,
    audio_timeline: Optional[dict] = None,
    capture_evidence: Optional[dict] = None,
    firestore_client: Any = None,
    invalidate_client_processing: bool = True,
    return_segments: bool = False,
    preserve_unseen: bool = False,
    live_segments: Optional[List[dict]] = None,
    live_producer: LiveProducer | None = None,
    live_capture_reasons: Optional[Dict[str, str]] = None,
    live_capture_proofs: Optional[Dict[str, CaptureWindowProof]] = None,
    segment_update_fields: Optional[tuple[str, ...]] = None,
    owner_recognition_diagnostics: Optional[dict] = None,
    require_row: Optional[Callable[[dict], bool]] = None,
    guard: Optional[Callable[[Any], None]] = None,
    stage_tail_rewrite: Optional[Callable[[Any, Any, dict, dict, bool], Callable[[], None] | None]] = None,
):
    """Merge live speech transactionally against the current receipt and pinned timeline.

    ``require_row`` is judged on the stored row inside the write transaction; a False answer
    writes nothing and returns False, so a caller's earlier read cannot go stale.
    ``guard`` is called with the transaction after that check and before any write, so its
    reads join this transaction's conflict set; an exception from it writes nothing and propagates.

    Field-only writes preserve stored text/spans. Live writes return the durable
    merge and clear any hash-bound client projection that the new transcript
    invalidates. ``invalidate_client_processing=False`` avoids a redundant clear
    only when no projection is stored. The first audio-timeline marker and its
    origin pin atomically; later callers cannot move that origin.
    """
    if live_segments is not None and segment_update_fields is not None:
        raise ValueError('Live merge and field-only segment updates are mutually exclusive')
    if segment_update_fields is not None and not set(segment_update_fields) <= {
        'translations',
        'person_id',
        'is_user',
        'speaker_identity_status',
        'speaker_match_source',
    }:
        raise ValueError('Field-only writers cannot change segment identity or speech boundaries')
    client = firestore_client if firestore_client is not None else get_firestore_client()
    doc_ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)

    from utils.enrichment import tail_refresh

    v3_recording = [False]
    wake_rewrite: Callable[[], None] | None = None
    staged_rewrite = False
    rewrite_epoch = None

    @track_queue_transaction(firestore.transactional)
    def _write_segments(transaction, deferred=False):
        nonlocal wake_rewrite, staged_rewrite, rewrite_epoch
        wake_rewrite = None
        staged_rewrite = False
        doc_snapshot = doc_ref.get(transaction=transaction)
        if deferred:
            tail_refresh.require_retry_source(client, transaction, uid, conversation_id, doc_snapshot, rewrite_epoch)
        if not getattr(doc_snapshot, 'exists', False):
            return False
        current = doc_snapshot.to_dict() or {}
        v3_recording[0] = bool(current.get('recording'))
        if current.get('record_projection_revision') and segment_update_fields is None:
            # The durable record owns the finalized capture. A delayed socket
            # flush cannot append its provisional twin after projection.
            return False
        if not permits_flush(client, transaction, uid, conversation_id, current, live_producer):
            return False
        if require_row is not None and not require_row(current):
            return False
        if guard is not None:
            guard(transaction)
        doc_level = current.get('data_protection_level') or data_protection_level or 'standard'
        receipt = decode_manual_speaker_assignments(
            uid, current.get('manual_speaker_assignments'), bool(current.get('manual_speaker_assignments_compressed'))
        )
        planned = None
        prior_commits: list[list[str]] = []
        if live_segments is not None:
            raw_segments = current.get('transcript_segments')
            persisted = _decode_transcript_segments_strict(
                uid, [] if raw_segments is None else raw_segments, bool(current.get('transcript_segments_compressed'))
            )
            if 'live_transcript_replay_receipt' in current:
                prior_commits = replay_receipt_commits(
                    _reveal_json_value(current['live_transcript_replay_receipt'], uid, True),
                    doc_ref.path,
                )
            planned = merge_live_segments(
                persisted,
                live_segments,
                receipt,
                absorbed_ids=[absorbed_id for commit in prior_commits for absorbed_id in commit],
                capture_reasons=live_capture_reasons,
                capture_proofs=live_capture_proofs,
            )
        remap = planned.absorbed_into if planned is not None else {}
        if remap:
            receipt = remap_absorbed_receipt(receipt, remap)
        incoming = planned.segments if planned is not None else list(segments)
        if planned is not None:
            # Inference may update identity fields, never replay cached text/spans.
            identities = {s.get('id'): s for s in segments}
            incoming = [
                (
                    dict(
                        s,
                        **{
                            k: identities[s.get('id')][k]
                            for k in ('person_id', 'is_user', 'speaker_identity_status', 'speaker_match_source')
                            if k in identities[s.get('id')]
                        },
                    )
                    if s.get('id') in identities
                    else s
                )
                for s in incoming
            ]
        if segment_update_fields is not None:
            persisted = _decode_transcript_segments_strict(
                uid, current.get('transcript_segments', []), bool(current.get('transcript_segments_compressed'))
            )
            updates = {s.get('id'): s for s in incoming}
            incoming = [
                dict(
                    s,
                    **{
                        k: updates.get(s.get('id'), {})[k]
                        for k in segment_update_fields
                        if k in updates.get(s.get('id'), {})
                    },
                )
                for s in persisted
            ]
        elif preserve_unseen and planned is None:
            known = {s.get('id') for s in incoming}
            persisted = _decode_transcript_segments_strict(
                uid, current.get('transcript_segments', []), bool(current.get('transcript_segments_compressed'))
            )
            incoming.extend(s for s in persisted if s.get('id') not in known)
            incoming.sort(key=lambda s: (s.get('start', 0), s.get('end', 0)))
        accepted = apply_manual_assignments(incoming, receipt)
        if current.get('has_transcript_corrections'):
            from utils.agent_capabilities.transcripts import load_entries, originals, preserves_correction_anchors

            accepted = originals(accepted)
            captured = decode_transcript_segments_verified(
                uid, current.get('transcript_segments') or [], bool(current.get('transcript_segments_compressed'))
            )
            corrections = load_entries(uid, conversation_id, firestore_client=client, transaction=transaction)
            if not preserves_correction_anchors(captured, accepted, corrections):
                return False
        score_updates = []
        try:
            score_updates = match_scores.merge(
                match_scores.from_segments(segments), match_scores.from_segments(accepted)
            )
        except Exception:
            _drop_match_scores({})
        # Numeric snapshots never count as transcript content or reach live deltas.
        accepted = [{k: v for k, v in segment.items() if k != match_scores.FIELD} for segment in accepted]
        update_payload = {
            'transcript_segments': accepted,
            # Once a live generation has received content, empty cleanup must
            # never reclaim it even if an older in-memory snapshot is empty.
            'has_content': bool(current.get('has_content')) or bool(accepted),
        }
        rewrite = False
        pinned_timeline = isinstance(current.get('audio_timeline'), dict) and current.get('audio_timeline')
        if planned is not None and planned.fresh_segments:
            revision = (current.get('sync_content_revision') or 0) + 1
            eligible_lane = (
                not current.get('v3_derived')
                and not current.get('record_lane_owner')
                and not current.get('sync_merged_into')
                and not current.get('deleted')
                and python_owns_finalization(current)
            )
            finalizing = eligible_lane and current.get('status') in ('processing', 'completed')
            ordinary = finalizing and not current.get('recording')
            if ordinary or (eligible_lane and current.get('sync_live_target')):
                # Reuse the worker's revision fence only once processing can race
                # this append. Never let a live row become an automatic sync donor.
                update_payload['sync_content_revision'] = revision
                if ordinary:
                    update_payload['sync_live_target'] = True
            origin = current.get('started_at') if pinned_timeline else started_at or current.get('started_at')
            if finalizing and current.get('end_checkpoint_at') and isinstance(origin, datetime):
                starts = (
                    (
                        seg['audio_capture_start']
                        if seg.get('audio_capture_start') is not None
                        else origin.timestamp() + seg['start']
                    )
                    for seg in planned.fresh_segments
                    if seg.get('audio_capture_start') is not None or seg.get('audio_alignment') != 'unplaced'
                )
                patch = late_tail_patch(current, starts, revision)
                if patch:
                    update_payload.update(patch, sync_content_revision=revision)
                    rewrite = ordinary and current.get('status') == 'completed'
            elif ordinary and current.get('status') == 'completed' and not current.get('end_checkpoint_at'):
                # Exact-id and automatic finalization have no End checkpoint.
                # A prior pendant sync may hold short tails as immaterial. Use
                # its one late run, without overriding an exhausted budget.
                hold = current.get(processing_hold.FIELD)
                if hold and (hold.get('late_runs') or 0) < processing_hold.MAX_LATE_RUNS:
                    update_payload['end_tail_revision'] = revision
                rewrite = True
        summary_delivery.rearm_on_revision_change(current, update_payload)
        if score_updates:
            try:
                score_current = dict(current)
                _reveal_match_scores_for_read(score_current, uid)
                update_payload[match_scores.FIELD] = match_scores.merge(
                    score_current.get(match_scores.FIELD), score_updates
                )
            except Exception:
                _drop_match_scores(update_payload)
        if owner_recognition_diagnostics is not None:
            update_payload[owner_diagnostics.FIELD] = owner_recognition_diagnostics
        if capture_evidence is not None:
            update_payload['capture_evidence'] = capture_evidence
        if remap:
            update_payload['manual_speaker_assignments'] = receipt
            update_payload['live_transcript_replay_receipt'] = _protect_json_value(
                {'commits': [*prior_commits, list(remap)][-LIVE_TRANSCRIPT_REPLAY_RECEIPT_COMMIT_LIMIT:]},
                uid,
                'enhanced',
            )
        if finished_at:
            update_payload['finished_at'] = finished_at
            update_payload.update(
                lifecycle_clocks.segment_activity_updates(uid, current, finished_at, live_segments, started_at)
            )
        if audio_timeline is not None and not pinned_timeline:
            # Fenced compare-and-set: the marker and the projected first-audio
            # origin land in the same transaction, exactly once per row.
            update_payload['audio_timeline'] = audio_timeline
            if started_at:
                update_payload['started_at'] = started_at
        elif started_at and not pinned_timeline:
            update_payload['started_at'] = started_at
        # With the marker already present, a stale started_at is ignored: the
        # origin was pinned with the marker and must not move.
        from utils.conversations.recorded_time import write_span

        update_payload.update(write_span({**current, **update_payload}, arrival_at=datetime.now(timezone.utc)))
        # A proven additive live append cannot revoke old display text. Keep
        # these frequent writes off the explicit Home preparation path; edits,
        # removals, re-attribution and moved origins retain the normal fence.
        prior_by_id = {s.get('id'): s for s in persisted} if live_segments is not None else {}
        after_by_id = {s.get('id'): s for s in accepted}
        speech_fields = ('text', 'person_id', 'person_name', 'is_user', 'speaker')
        if (
            live_segments is not None
            and current.get('status') == 'in_progress'
            and (not started_at or started_at == current.get('started_at'))
            and update_payload.get('recorded_start', current.get('recorded_start')) == current.get('recorded_start')
            and all(
                sid in after_by_id and all(before.get(k) == after_by_id[sid].get(k) for k in speech_fields)
                for sid, before in prior_by_id.items()
            )
        ):
            update_payload['home_append_only'] = True
        if current.get('recording'):
            update_payload.update(
                v3_pending=True, v3_pending_since=current.get('v3_pending_since') or datetime.now(timezone.utc)
            )
            if segment_update_fields is None:
                # The landing time commits with the speech it describes, and only when speech changed:
                # field-only writes and no-op retries must not extend the v3 lock.
                from config.conversations_v3 import SPEECH_LANDED_FIELD

                before = persisted if live_segments is not None else None
                if before is None:
                    raw = current.get('transcript_segments') or []
                    before = _decode_transcript_segments_strict(
                        uid, raw, bool(current.get('transcript_segments_compressed'))
                    )
                speech = ('id', 'start', 'end', 'text')
                if [[r.get(k) for k in speech] for r in before] != [[r.get(k) for k in speech] for r in accepted]:
                    update_payload[SPEECH_LANDED_FIELD] = datetime.now(timezone.utc)
        prepared_payload = _prepare_conversation_for_write(
            update_payload,
            uid,
            doc_level,
            preserve_transcript_identity=bool(current.get('has_transcript_corrections')),
            conversation_id=conversation_id,
            conversation_state=current,
            allow_offload=not transcript_multipart.is_multipart(current.get('transcript_segments')),
        )
        replacement = transcript_part_retirement.plan_replacement(
            transaction, doc_ref, uid, current, accepted, prepared_payload, firestore_client=client
        )
        if invalidate_client_processing:
            clear_client_processing(prepared_payload)
        elif any(current.get(field) is not None for field in PROJECTION_FAMILY_FIELDS):
            # Opt-out skips the sentinel so the ~0.6s live loop stays cheap when
            # no projection exists. A projection that is really there (overlap
            # with finalize) must still be cleared in this same write.
            clear_client_processing(prepared_payload)
        guard_match_score_size(prepared_payload, current, getattr(doc_ref, 'path', None))
        _merge_owner_diagnostics(prepared_payload, current, getattr(doc_ref, 'path', None))
        if rewrite and stage_tail_rewrite is not None and tail_refresh.eligible(current):
            rewrite_epoch = current.get('finalization_owner_epoch')
            wake_rewrite = stage_tail_rewrite(client, transaction, current, prepared_payload, deferred)
            staged_rewrite = True
        if replacement is not None:
            replacement.stage(transaction, doc_ref)
        stage_conversation_flow(transaction, current, prepared_payload)
        transaction.update(doc_ref, prepared_payload)
        if planned is not None:
            return planned.with_segments(accepted)
        return accepted if return_segments else True

    try:
        try:
            result = run_preloaded_transactional(client, _write_segments)
        except Exception as error:
            if not isinstance(error, tail_refresh.EnqueueFailed) and not (
                staged_rewrite and tail_refresh.retry_commit(error, uid, conversation_id)
            ):
                raise
            # Discard any staged writes. Re-read speech, ownership and privacy
            # fences in a fresh transaction before persisting a repair marker.
            result = run_preloaded_transactional(client, _write_segments, True)
    except (
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
        transcript_multipart.InvalidMultipartTranscript,
    ):
        return False
    if result is not False:
        if wake_rewrite is not None:
            wake_rewrite()
        invalidate_people_stats_cache(uid)
        if v3_recording[0]:
            from utils.conversations.v3.triggers import changed

            changed(uid, conversation_id, source='speech_write')
    return result


def translation_materialization_is_current(
    uid: str,
    conversation: Dict[str, Any],
    segment: Dict[str, Any],
    target: str,
    policy_version: str,
    source_hint: str = '',
) -> bool:
    """Treat missing or mismatched private provenance as a cache miss."""
    raw = conversation.get('translation_materializations')
    try:
        metadata = _reveal_json_value(raw, uid, True) if raw is not None else {}
    except (ValueError, TypeError, json.JSONDecodeError, zlib.error):
        return False
    if not isinstance(metadata, dict):
        return False
    segment_records = metadata.get(segment.get('id'))
    record = segment_records.get(target) if isinstance(segment_records, dict) else None
    stored_translations = segment.get('translations')
    candidates = stored_translations if isinstance(stored_translations, list) else []
    translation = next((item for item in candidates if isinstance(item, dict) and item.get('lang') == target), None)
    source_text = segment.get('text')
    translated_text = translation.get('text') if isinstance(translation, dict) else None
    return bool(
        isinstance(record, dict)
        and isinstance(source_text, str)
        and isinstance(translated_text, str)
        and record.get('source') == hashlib.sha256(source_text.encode('utf-8')).hexdigest()
        and record.get('translation') == hashlib.sha256(translated_text.encode('utf-8')).hexdigest()
        and record.get('policy') == policy_version
        and record.get('source_hint') == (source_hint.strip().lower() or 'detect-v1')
    )


def materialize_translation(
    uid: str,
    conversation_id: str,
    segment_id: str,
    source_text: str,
    target: str,
    translated_text: str,
    *,
    source_hint: str = '',
    policy_version: str = 'legacy',
    admission_kind: str = 'live',
    reservation: TranslationReservation | None = None,
    firestore_client: Any = None,
    live_producer: LiveProducer | None = None,
) -> Optional[Dict[str, Any]]:
    """Fence a display translation against the current source and merge one target."""
    if not segment_id or not source_text or not target or not translated_text:
        return None
    config = resolve_ondemand_config()
    if policy_version != 'legacy' and not (config.gate_enabled if admission_kind == 'live' else config.onopen_enabled):
        return None
    client = firestore_client if firestore_client is not None else get_firestore_client()
    doc_ref = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    source_digest = hashlib.sha256(source_text.encode('utf-8')).hexdigest()
    value_digest = hashlib.sha256(translated_text.encode('utf-8')).hexdigest()

    @track_queue_transaction(firestore.transactional)
    def _write(transaction):
        # Kill-switch recheck at COMMIT time (Luna R3-4): a transaction retry
        # must not land a viewed result after the gate flipped off mid-flight.
        commit_config = resolve_ondemand_config()
        if policy_version != 'legacy' and not (
            commit_config.gate_enabled if admission_kind == 'live' else commit_config.onopen_enabled
        ):
            return None
        snapshot = doc_ref.get(transaction=transaction)
        if not getattr(snapshot, 'exists', False):
            return None
        current = snapshot.to_dict() or {}
        if admission_kind == 'live' and not permits_flush(
            client, transaction, uid, conversation_id, current, live_producer
        ):
            return None
        if is_soft_deleted(current) or current.get('is_locked'):
            return None
        segments = _decode_transcript_segments_strict(
            uid, current.get('transcript_segments', []), bool(current.get('transcript_segments_compressed'))
        )
        selected = next(
            (
                segment
                for index, segment in enumerate(segments)
                if (segment.get('id') or legacy_conversation_segment_id(conversation_id, index)) == segment_id
            ),
            None,
        )
        projected = segments
        if current.get('has_transcript_corrections'):
            from utils.agent_capabilities.transcripts import apply_entries, load_entries

            projected = apply_entries(
                segments, load_entries(uid, conversation_id, firestore_client=client, transaction=transaction)
            )
        visible = projected[segments.index(selected)] if selected is not None else None
        if visible is None or visible.get('text') != source_text:
            return None
        raw_metadata = current.get('translation_materializations')
        try:
            metadata = _reveal_json_value(raw_metadata, uid, True) if raw_metadata is not None else {}
        except (ValueError, TypeError, json.JSONDecodeError, zlib.error):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        by_target = metadata.get(segment_id)
        if not isinstance(by_target, dict):
            by_target = {}
        prior = by_target.get(target)
        existing = next(
            (value for value in selected.get('translations', []) or [] if value.get('lang') == target), None
        )
        if (
            policy_version == 'legacy'
            and isinstance(prior, dict)
            and prior.get('policy') == 'viewed_v1'
            and prior.get('source') == source_digest
            and isinstance(existing, dict)
            and prior.get('translation') == hashlib.sha256(existing.get('text', '').encode('utf-8')).hexdigest()
        ):
            return selected
        selected['translations'] = [
            value for value in selected.get('translations', []) or [] if value.get('lang') != target
        ] + [{'lang': target, 'text': translated_text}]
        by_target[target] = {
            'source': source_digest,
            'translation': value_digest,
            'source_hint': source_hint.strip().lower() or 'detect-v1',
            'policy': policy_version,
            # Policy model identity; provider usage records the actual route, including BYOK.
            'model': LUNA_MODEL if policy_version == 'viewed_v1' else 'legacy-configured',
            'prompt': 'v1' if policy_version == 'viewed_v1' else 'legacy',
        }
        metadata[segment_id] = by_target
        level = current.get('data_protection_level', 'standard')
        payload = _prepare_conversation_for_write(
            {'transcript_segments': segments},
            uid,
            level,
            preserve_transcript_identity=bool(current.get('has_transcript_corrections')),
            conversation_id=conversation_id,
            conversation_state=current,
            allow_offload=not transcript_multipart.is_multipart(current.get('transcript_segments')),
        )
        payload['translation_materializations'] = _protect_json_value(metadata, uid, 'enhanced')
        payload['translation_materializations_compressed'] = True
        if reservation is not None and not reservation_is_current(reservation):
            return None
        replacement = transcript_part_retirement.plan_replacement(
            transaction,
            doc_ref,
            uid,
            current,
            segments,
            payload,
            firestore_client=client,
        )
        guard_match_score_size(payload, current, getattr(doc_ref, 'path', None))
        if replacement is not None:
            replacement.stage(transaction, doc_ref)
        transaction.update(doc_ref, payload)
        return {
            **selected,
            'text': source_text,
            **({'original_text': selected['text']} if current.get('has_transcript_corrections') else {}),
        }

    try:
        return run_preloaded_transactional(client, _write)
    except (
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
        transcript_multipart.InvalidMultipartTranscript,
    ):
        return None


# ***********************************
# ********** VISIBILITY *************
# ***********************************


# A claim this old is treated as abandoned: the process that took it died
# mid-dispatch, and holding the recipient hostage forever would make the send
# unretryable. Comfortably longer than the provider request timeout.
SHARE_EMAIL_CLAIM_TTL_SECONDS = 180


def _in_flight_field(email: str) -> str:
    """Field path for one recipient's dispatch claim.

    An address contains characters (dots, `@`) that Firestore's field-path
    syntax reads as structure, so the segment is quoted by the client's own
    FieldPath rather than by hand — escaping only the dots still left `@`
    unparseable and failed the write.
    """
    from google.cloud.firestore_v1.field_path import FieldPath

    return FieldPath('share_email_in_flight', email).to_api_repr()


def reserve_share_email_recipients(
    uid: str, conversation_id: str, emails: list[str], *, now_epoch: float | None = None
) -> tuple[list[str], list[str], list[str]]:
    """Atomically decide who this request owns dispatching.

    Returns ``(to_dispatch, already_sent, in_flight_elsewhere)``.

    Two ledgers, deliberately distinct. ``share_email_sent_to`` means an email
    definitively went out; ``share_email_in_flight`` means some request is
    dispatching right now. Collapsing them lets a concurrent duplicate report
    success for a send that is still in flight — and if that send then fails and
    releases its claim, nobody sent anything while somebody was told otherwise.
    A caller that finds a live claim it does not own is told so, not lied to.
    """
    import time as _time

    from google.cloud import firestore as gc_firestore

    stamp = now_epoch if now_epoch is not None else _time.time()
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)

    @gc_firestore.transactional
    def _reserve(transaction):
        snapshot = conversation_ref.get(transaction=transaction)
        data = snapshot.to_dict() or {}
        sent = {e for e in (data.get('share_email_sent_to') or []) if isinstance(e, str)}
        raw_in_flight = data.get('share_email_in_flight')
        in_flight = raw_in_flight if isinstance(raw_in_flight, dict) else {}

        to_dispatch: list[str] = []
        already_sent: list[str] = []
        in_flight_elsewhere: list[str] = []
        claims: dict[str, float] = {}
        for email in emails:
            if email in sent:
                already_sent.append(email)
                continue
            claimed_at = in_flight.get(email)
            fresh = isinstance(claimed_at, (int, float)) and (stamp - claimed_at) < SHARE_EMAIL_CLAIM_TTL_SECONDS
            if fresh:
                in_flight_elsewhere.append(email)
                continue
            to_dispatch.append(email)
            claims[_in_flight_field(email)] = stamp

        if claims:
            transaction.update(conversation_ref, claims)
        return to_dispatch, already_sent, in_flight_elsewhere

    return run_transactional(db, _reserve)


def confirm_share_email_recipients(uid: str, conversation_id: str, emails: list[str]) -> None:
    """Record a definitive send and drop its in-flight claim, in that order."""
    from google.cloud import firestore as gc_firestore

    if not emails:
        return
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    update: dict[str, object] = {'share_email_sent_to': gc_firestore.ArrayUnion(emails)}
    for email in emails:
        update[_in_flight_field(email)] = gc_firestore.DELETE_FIELD
    conversation_ref.update(update)


def release_share_email_recipients(uid: str, conversation_id: str, emails: list[str]) -> None:
    """Drop claims after a definitive failure so a retry can dispatch again.

    Only the in-flight claim is dropped; nothing is removed from the sent
    ledger, because a recipient only lands there once delivery was definitive.
    """
    from google.cloud import firestore as gc_firestore

    if not emails:
        return
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    conversation_ref.update({_in_flight_field(email): gc_firestore.DELETE_FIELD for email in emails})


def _visibility_patch(uid: str, visibility: str) -> dict:
    return {
        'visibility': visibility,
        'owner_uid': uid if visibility in ('shared', 'public') else firestore.DELETE_FIELD,
    }


def set_conversation_visibility(uid: str, conversation_id: str, visibility: str):
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    conversation_ref.update(_visibility_patch(uid, visibility))


def publish_conversation_visibility_if_private(uid: str, conversation_id: str):
    """Atomically flip visibility private→shared, preserving concurrent shares.

    The write carries a last_update_time precondition from the same read that
    observed 'private', so a concurrent writer (including one setting 'public')
    voids this publish instead of being downgraded. Returns
    ``(published, update_time)`` where ``update_time`` is the publish write's
    own WriteResult timestamp — the CAS token for rollback. ``(False, None)``
    means the conversation was (or became) link-visible some other way and this
    request must neither re-publish nor roll back.
    """
    from google.api_core import exceptions as gcloud_exceptions

    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    for _ in range(3):
        snapshot = conversation_ref.get()
        data = snapshot.to_dict() or {}
        if data.get('visibility') in ('shared', 'public'):
            return (False, None)
        try:
            result = conversation_ref.update(
                _visibility_patch(uid, 'shared'),
                option=db.write_option(last_update_time=snapshot.update_time),
            )
            return (True, getattr(result, 'update_time', None))
        except gcloud_exceptions.FailedPrecondition:
            continue
    # Retries exhausted under contention. Only concede when another writer
    # actually made the conversation link-visible; a still-private doc means
    # nothing may be emailed (the link would be dead), so fail definitively.
    final = conversation_ref.get().to_dict() or {}
    if final.get('visibility') in ('shared', 'public'):
        return (False, None)
    raise RuntimeError('could not publish conversation visibility under contention')


def set_conversation_visibility_if_unchanged(uid: str, conversation_id: str, visibility: str, last_update_time) -> bool:
    """Write visibility only if the doc is untouched since ``last_update_time``.

    Firestore's native precondition makes this an ownership check: any
    concurrent write — even one that stored the same visibility value — bumps
    update_time and fails the precondition, so a rollback can never clobber
    another actor's share. Returns False when skipped.
    """
    from google.api_core import exceptions as gcloud_exceptions

    if last_update_time is None:
        return False
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    try:
        conversation_ref.update(
            _visibility_patch(uid, visibility),
            option=db.write_option(last_update_time=last_update_time),
        )
        return True
    except gcloud_exceptions.FailedPrecondition:
        return False


def set_conversation_starred(uid: str, conversation_id: str, starred: bool):
    return _edit_visible_conversation(uid, conversation_id, {'starred': starred})


def unlock_all_conversations(uid: str, *, limit: Optional[int] = None) -> int:
    """Unlock all locked rows, or one bounded page when limit is supplied."""
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    locked_conversations_query = conversations_ref.where(filter=FieldFilter('is_locked', '==', True))

    from database.locked_content import unlock_query_rows
    from database.legal_holds import external_write_fence

    with external_write_fence(uid):
        total = unlock_query_rows(
            db,
            locked_conversations_query,
            {'is_locked': False},
            limit=limit,
            on_commit=lambda: invalidate_people_stats_cache(uid),
        )
        logger.info(f"Unlocked all conversations for user {uid}")
        return total


# ****************************************
# ********** POSTPROCESSING **************
# ****************************************


def get_conversation_transcripts_by_model(uid: str, conversation_id: str):
    user_ref = db.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    deepgram_ref = conversation_ref.collection('deepgram_streaming')
    soniox_ref = conversation_ref.collection('soniox_streaming')
    speechmatics_ref = conversation_ref.collection('speechmatics_streaming')
    whisperx_ref = conversation_ref.collection('fal_whisperx')
    prerecorded_ref = conversation_ref.collection('prerecorded')

    # Sort each provider's segments by start time, tolerating a legacy/partial doc missing 'start'
    # (a bare x['start'] would KeyError and 500 the whole transcripts response).
    results = {
        'deepgram': list(sorted([doc.to_dict() for doc in deepgram_ref.stream()], key=lambda x: x.get('start', 0))),
        'soniox': list(sorted([doc.to_dict() for doc in soniox_ref.stream()], key=lambda x: x.get('start', 0))),
        'speechmatics': list(
            sorted([doc.to_dict() for doc in speechmatics_ref.stream()], key=lambda x: x.get('start', 0))
        ),
        'whisperx': list(sorted([doc.to_dict() for doc in whisperx_ref.stream()], key=lambda x: x.get('start', 0))),
        'prerecorded': list(
            sorted([doc.to_dict() for doc in prerecorded_ref.stream()], key=lambda x: x.get('start', 0))
        ),
    }
    # These are separate diagnostic provider records, with no primary-capture
    # overlay anchors. Their identity projection still exposes captured text.
    return {
        provider: [{**segment, 'original_text': segment.get('text', '')} for segment in segments]
        for provider, segments in results.items()
    }


# ***********************************
# ********** OPENGLASS **************
# ***********************************


def store_conversation_photos(
    uid: str,
    conversation_id: str,
    photos: List[ConversationPhoto],
    *,
    firestore_client: Any = None,
) -> bool:
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    conversation_ref = user_ref.collection(conversations_collection).document(conversation_id)
    photos_ref = conversation_ref.collection('photos')

    @firestore.transactional
    def _store(transaction) -> bool:
        conversation_snapshot = conversation_ref.get(transaction=transaction)
        raw = conversation_snapshot.to_dict() if getattr(conversation_snapshot, 'exists', False) else None
        if not raw or is_soft_deleted(raw):
            return False
        level = raw.get('data_protection_level', 'standard')
        for photo in photos:
            photo_id = photo.id or str(uuid.uuid4())
            data = {**photo.model_dump(), 'id': photo_id}
            transaction.set(photos_ref.document(photo_id), prepare_photo_for_write(data, uid, level))
        transaction.update(conversation_ref, {'has_content': True, 'has_photos': True})
        return True

    return run_transactional(client, _store)


# ********************************
# ********** SYNCING *************
# ********************************


@set_data_protection_level(data_arg_name='incoming')
def assign_sync_conversation(
    uid: str,
    incoming: dict,
    *,
    candidate_id=None,
    target_id=None,
    firestore_client=None,
    before_assign: Callable[[Any], None] | None = None,
    validate_plan: Callable[[Any, dict], None] | None = None,
    after_assign: Callable[[Any, tuple], None] | None = None,
    retry_contention: bool = False,
    timing: bool = False,
    defer_index: Callable[[str, str | None, list[str]], None] | None = None,
    absorb_contained_processed_donor: bool = False,
    exclude_recording_denied: bool = False,
):
    """Atomically choose, create or append a sync conversation; ``timing`` logs bounded sub-phases.

    ``defer_index`` coalesces post-commit convergence by canonical (None for donor-only deletes).
    Only the fenced batch projector sets ``exclude_recording_denied``. A denied discovered target
    aborts before writes and retries unbound with a new candidate lookup and live discovery.
    """
    from utils.conversations.recorded_time import write_span

    incoming = {**incoming, **write_span(incoming, arrival_at=datetime.now(timezone.utc))}
    from utils.sync.assignment import SyncDiscoveredTargetDenied, assign_in_transaction
    from config.sync_lineage import sync_lineage_resolve_enabled
    from utils.sync.intake_completion import log_assignment_observations

    # The coordinator/projection already validated S1 and cohort admission.
    # Rechecking membership here can refresh its Firestore cache on the hot path.
    lineage_eligible = incoming.get('_sync_lineage_eligible') is True and sync_lineage_resolve_enabled()

    clock = SyncAssignmentClock(logger, enabled=timing)
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)

    discovery = SyncAssignmentDiscovery(lineage_eligible)
    absorbed: list[str] = []
    skip_search_index_ids: list[str] = []

    score_snapshots: dict = {}

    def decode(raw):
        if raw.get('id'):
            score_snapshots[raw['id']] = raw
        # Never turn a corrupt/encrypted transcript into [] and overwrite it.
        result = copy.deepcopy(raw)
        result['transcript_segments'] = _decode_transcript_segments_strict(
            uid, raw.get('transcript_segments', []), bool(raw.get('transcript_segments_compressed'))
        )
        if raw.get('manual_speaker_assignments') is not None:
            result['manual_speaker_assignments'] = decode_manual_speaker_assignments(
                uid, raw.get('manual_speaker_assignments'), bool(raw.get('manual_speaker_assignments_compressed'))
            )
        else:
            result.pop('manual_speaker_assignments', None)
        # Never decode here (every same-chain replay would pay it) and never
        # hand the blob to the logical encoder; the encode seam preserves it.
        result.pop(OPEN_LOOP_EXTRACTIONS_FIELD, None)
        result.pop(OPEN_LOOP_EXTRACTIONS_COMPRESSED_FIELD, None)
        from utils.sync.size_telemetry import remember_size_payload

        remember_size_payload(result.get('id'), result)
        _reveal_match_scores_for_read(result, uid)
        return result

    attempted: dict[str, str] = {}

    @track_queue_transaction(firestore.transactional)
    def assign(transaction, full_ids=frozenset()):
        clock.attempt()
        score_snapshots.clear()
        # Projection guards only read; after_assign only writes in this transaction.
        if before_assign is not None:
            with clock.timed('fence'):
                before_assign(transaction)

        def encode(payload):
            with clock.timed('encode'):
                if validate_plan is not None:
                    validate_plan(transaction, payload)
                return encode_sync_assignment_plan(
                    uid, client, transaction, payload, score_snapshots.get(payload.get('id'))
                )

        def record_obligations():
            # Registration and visibility are separate commits. Reread the
            # canonical obligation in the transaction that replaces the text.
            _, segment = record_identity(uid, target_id)
            job = client.collection(f'batch_pipeline_{current_stage()}_jobs').document(segment)
            return (job.get(transaction=transaction).to_dict() or {},)

        with clock.timed('plan'):
            planned = assign_in_transaction(
                transaction,
                user_ref,
                incoming,
                candidate_id=candidate_id,
                target_id=target_id,
                decode=decode,
                encode=encode,
                invalidate=clear_client_processing,
                full_ids=full_ids,
                live_candidate_ids=discovery.candidate_ids,
                absorbed=absorbed,
                skip_search_index_ids=skip_search_index_ids,
                absorb_contained_processed_donor=absorb_contained_processed_donor,
                exclude_recording_denied=exclude_recording_denied,
                **({'record_obligations': record_obligations} if incoming.get('_batch_replace_live') else {}),
                **discovery.plan_kwargs(),
            )
        # Remember the candidate before the transaction commits.
        attempted['canonical'] = planned[0]['id']
        if after_assign is not None:
            with clock.timed('persist'):
                after_assign(transaction, planned)
        clock.body_done()
        return planned

    def discover_live_candidates():
        with clock.timed('live_overlap'):
            discovery.discover(user_ref, incoming, find_sync_live_overlap_candidates)

    with clock.call():
        if not target_id and (
            (incoming.get('client_device_id') and live_overlap_enabled()) or shadow_or_serve('CAPTURE_COVERAGE_MODE')
        ):
            discover_live_candidates()
        # Donors (deleted/discarded redirects) and the canonical row are known only after the commit.
        with clock.timed('transaction'), bump_conversation_epochs(
            uid, [target_id, candidate_id, *discovery.candidate_ids], writer=EpochWriter.SYNC
        ) as epoch:

            def run_assignment():
                return discovery.run(
                    lambda full_ids: run_sync_assignment(
                        client,
                        assign,
                        full_ids,
                        retry_contention=retry_contention,
                    ),
                    lambda: attempted.get('canonical'),
                    discover_live_candidates,
                )

            try:
                result = run_assignment()
            except SyncDiscoveredTargetDenied:
                # Nothing was written. Reassign as an unbound unit; the transaction
                # still skips a denied row offered as candidate or live overlap.
                target_id = None
                incoming = {
                    k: v
                    for k, v in incoming.items()
                    if k not in ('_sync_discovered_target', '_sync_lineage_binding', '_batch_require_live_target')
                }
                candidate_id = _unbound_candidate_id(uid, incoming)
                if (incoming.get('client_device_id') and live_overlap_enabled()) or shadow_or_serve(
                    'CAPTURE_COVERAGE_MODE'
                ):
                    discover_live_candidates()
                epoch.add(candidate_id, *discovery.candidate_ids)
                result = run_assignment()
            conversation, created, _ = result
            epoch.add(conversation.get('id'), *absorbed)
        log_assignment_observations(conversation, lineage_eligible=lineage_eligible)
        output_ids = [conversation['id'], *(row['id'] for row, _ in conversation.get('_sync_size_rollover_rows', []))]
        for retired_id in sorted({*output_ids, *absorbed}):
            stop_quiet_check_for_conversation(uid, retired_id, firestore_client=client)
        sync_output_ids = [cid for cid in output_ids if cid not in skip_search_index_ids]
        donors = conversation.get('sync_merged_from') or []
        if defer_index is not None:
            clock.donors = len(absorbed)
            donors = sorted({*donors, *absorbed})
            if sync_output_ids:
                for output_id in sync_output_ids:
                    defer_index(uid, output_id, donors)
            elif donors:
                defer_index(uid, None, donors)
            else:
                invalidate_people_stats_cache(uid)
        else:
            with clock.timed('index'):
                clock.donors = len(donors)
                index_sync_assignment(uid, sync_output_ids, donors)
    return result


def _unbound_candidate_id(uid: str, incoming: dict) -> Optional[str]:
    """The temporal candidate hint the projector gives an unbound unit."""
    if not incoming.get('transcript_segments') or incoming.get('capture_time_trust') == 'untrusted':
        return None
    candidate = get_closest_fenced_conversation_to_timestamps(
        uid, int(incoming['started_at'].timestamp()), int(incoming['finished_at'].timestamp())
    )
    return candidate['id'] if candidate else None


def index_sync_assignment(uid: str, conversation_ids, donor_ids) -> None:
    """Delete redirects directly and converge remaining survivors from current state after commit."""
    invalidate_people_stats_cache(uid)
    donors = list(dict.fromkeys(str(donor_id) for donor_id in donor_ids))
    for donor_id in donors:
        delete_for("merge", _delete_conversation_search_index, uid, donor_id)
    for conversation_id in dict.fromkeys(conversation_ids):
        if conversation_id not in donors:
            _sync_conversation_search_index(uid, conversation_id)


def eligible_merge_target(conversation: Optional[dict], *, user_sync_enabled: Optional[bool] = None) -> bool:
    """Whether synced audio may merge into this conversation (#10033).

    A soft-deleted tombstone must never absorb new segments: the user cannot
    see it, so merged audio disappears — recordings that "never create a
    conversation". Discarded rows stay eligible; the merge path reprocesses
    and revives them. When ``user_sync_enabled`` is passed (by the fenced batch
    projector path), a ``batch_live_v1`` conversation denied by recording policy
    is excluded as well.
    """
    return (
        bool(conversation)
        and not conversation.get('v3_derived')
        and not is_soft_deleted(conversation)
        and (user_sync_enabled is None or not recording_policy_denies(conversation, user_sync_enabled))
    )


def select_closest_conversation(
    conversations, start_timestamp: int, end_timestamp: int, *, user_sync_enabled: Optional[bool] = None
) -> Optional[dict]:
    """Pure closest-by-boundary choice among eligible merge targets (#10033)."""
    closest_conversation = None
    min_diff = float('inf')
    for conversation in conversations:
        if not eligible_merge_target(conversation, user_sync_enabled=user_sync_enabled):
            continue
        conversation_start_timestamp = conversation['started_at'].timestamp()
        conversation_end_timestamp = conversation['finished_at'].timestamp()
        diff1 = abs(conversation_start_timestamp - start_timestamp)
        diff2 = abs(conversation_end_timestamp - end_timestamp)
        if diff1 < min_diff or diff2 < min_diff:
            min_diff = min(diff1, diff2)
            closest_conversation = conversation
    return closest_conversation


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read)
@with_photos(get_conversation_photos)
def get_closest_conversation_to_timestamps(
    uid: str,
    start_timestamp: int,
    end_timestamp: int,
    *,
    window_seconds: int = 120,
    eligible: Optional[Callable[[dict], bool]] = None,
    exclude_recording_denied: bool = False,
) -> Optional[dict]:
    # ``window_seconds``/``eligible`` change bounds and post-filter only; the
    # query shape and its index are identical. Normal sync keeps the ±2 min hint.
    # Only the fenced batch projector sets ``exclude_recording_denied=True``,
    # lazily reading ``users/{uid}`` only when a returned batch_live_v1 neighbor
    # is not already denied by its own fields.
    start_threshold = datetime.fromtimestamp(start_timestamp, tz=timezone.utc) - timedelta(seconds=window_seconds)
    end_threshold = datetime.fromtimestamp(end_timestamp, tz=timezone.utc) + timedelta(seconds=window_seconds)

    user_ref = db.collection('users').document(uid)
    conversations_ref = user_ref.collection(conversations_collection)
    query = (
        conversations_ref.where(filter=FieldFilter('finished_at', '>=', start_threshold))
        .where(filter=FieldFilter('started_at', '<=', end_threshold))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
    )

    conversations = [doc.to_dict() for doc in query.stream()]
    logger.debug(f'get_closest_conversation_to_timestamps len(conversations) {len(conversations)}')
    if not conversations:
        return None

    for conversation in conversations:
        logger.debug("- %s %s %s", conversation['id'], conversation['started_at'], conversation['finished_at'])

    if eligible is not None:
        conversations = [conversation for conversation in conversations if eligible(conversation)]
    user_sync_enabled: Optional[bool] = True if exclude_recording_denied else None
    if exclude_recording_denied and any(
        isinstance(conversation, dict)
        and eligible_merge_target(conversation)
        and conversation.get('record_lane_owner') == 'batch_live_v1'
        and not recording_policy_denies(conversation, True)
        for conversation in conversations
    ):
        user_snapshot = user_ref.get()
        raw_user = user_snapshot.to_dict()
        user_sync_enabled = not account_recording_policy_denies(raw_user if isinstance(raw_user, dict) else {})
    closest_conversation = select_closest_conversation(
        conversations, start_timestamp, end_timestamp, user_sync_enabled=user_sync_enabled
    )
    if closest_conversation is None:
        logger.info('get_closest_conversation_to_timestamps: no eligible merge target (deleted rows excluded)')
        return None

    logger.info(f"get_closest_conversation_to_timestamps closest_conversation: {closest_conversation['id']}")
    return closest_conversation


_BASE_CLOSEST_CONVERSATION = get_closest_conversation_to_timestamps


def get_closest_fenced_conversation_to_timestamps(uid: str, start_timestamp: int, end_timestamp: int) -> Optional[dict]:
    """Candidate lookup for the fenced batch projector; excludes recording-policy-denied rows."""
    if get_closest_conversation_to_timestamps is _BASE_CLOSEST_CONVERSATION:
        return get_closest_conversation_to_timestamps(
            uid, start_timestamp, end_timestamp, exclude_recording_denied=True
        )
    return get_closest_conversation_to_timestamps(uid, start_timestamp, end_timestamp)


@transcript_multipart.bounded_read_attempt
@prepare_for_read(decrypt_func=prepare_conversation_for_read)
# No @with_photos: the only caller (listen send_last_conversation) sends the id, so a photos query was waste.
def get_last_completed_conversation(uid: str) -> Optional[dict]:
    conversations_ref = db.collection('users').document(uid).collection(conversations_collection)
    query = (
        conversations_ref.where(filter=FieldFilter('status', '==', ConversationStatus.completed))
        .order_by('created_at', direction=firestore.Query.DESCENDING)
        .limit(8)
    )
    conversations: List[Dict[str, Any]] = []
    for doc in query.stream():
        data = doc.to_dict()
        if data and not data.get('v3_derived') and not is_soft_deleted(data):
            conversations.append(data)
    conversation = conversations[0] if conversations else None
    return conversation


def promote_final_pass_if_current(
    uid,
    conversation_id,
    segments,
    *,
    expected_updated_at,
    clock_offset,
    owner_profile_compared=False,
    firestore_client=None,
):
    """Revision-fenced speaker-only promotion preserving the stored transcript."""
    if expected_updated_at is None or not authoritative_for(uid):
        return False
    from utils.conversations.final_pass_remap import remap_final_record

    client = firestore_client if firestore_client is not None else get_firestore_client()
    parent = client.collection('users').document(uid).collection(conversations_collection).document(conversation_id)
    deletion = client.collection('account_deletions').document(uid)

    @track_queue_transaction(firestore.transactional)
    def commit(transaction):
        if not authoritative_for(uid):
            return False
        snapshot = parent.get(transaction=transaction)
        deleting = deletion.get(transaction=transaction)
        current = snapshot.to_dict() or {}
        if (
            not snapshot.exists
            or account_deletion_marker_blocks_access(
                marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
            )
            or is_soft_deleted(current)
            or current.get('is_locked')
            or current.get('record_lane_owner') in {'batch_live_v1', 'batch_sync_v1'}
            or current.get('discarded')
            or current.get('status') != 'completed'
            or firestore_revision_datetime(snapshot.update_time) != expected_updated_at
        ):
            return False
        old = decode_transcript_segments_verified(
            uid, current.get('transcript_segments', []), bool(current.get('transcript_segments_compressed'))
        )
        receipt = decode_manual_speaker_assignments(
            uid, current.get('manual_speaker_assignments'), bool(current.get('manual_speaker_assignments_compressed'))
        )
        readable = prepare_conversation_for_read(copy.deepcopy(current), uid)
        if readable is None:
            return False
        patch = remap_final_record(
            old, [s.model_dump() for s in segments], receipt, readable.get('structured', {}), clock_offset=clock_offset
        )
        # Derived references/materializations outside structured have their own
        # contracts. Refuse promotion until those consumers support remapping.
        if current.get('translation_materializations') or current.get('apps_results') or current.get('note_claims'):
            return False
        # The owning write boundary reapplies the current, remapped receipt.
        patch['transcript_segments'] = apply_manual_assignments(
            patch['transcript_segments'], patch['manual_speaker_assignments']
        )
        patch['speaker_resolution'] = {
            'status': 'resolved',
            'owner_profile_compared': (
                True
                if owner_profile_compared
                and all(
                    s.get('speaker_identity_status') != 'no_match'
                    or str(s.get('speaker_match_source') or '').startswith('final_centroid:')
                    for s in patch['transcript_segments']
                )
                else None
            ),
            'participant_speaker_ids': sorted(
                {
                    s['speaker_id']
                    for s in patch['transcript_segments']
                    if s.get('speaker_id') is not None and s['speaker_id'] >= 0
                }
            ),
        }
        prepared = _prepare_conversation_for_write(
            patch,
            uid,
            current.get('data_protection_level') or 'standard',
            preserve_transcript_identity=bool(current.get('has_transcript_corrections')),
            conversation_id=conversation_id,
            conversation_state=current,
            allow_offload=not transcript_multipart.is_multipart(current.get('transcript_segments')),
        )
        replacement = transcript_part_retirement.plan_replacement(
            transaction,
            parent,
            uid,
            current,
            patch['transcript_segments'],
            prepared,
            firestore_client=client,
            deletion=deleting,
        )
        guard_match_score_size(prepared, current, getattr(parent, 'path', None))
        if replacement is not None:
            replacement.stage(transaction, parent)
        transaction.update(parent, prepared)
        return True

    try:
        written = run_preloaded_transactional(client, commit)
    except (
        transcript_pointer.TranscriptBlobAbsent,
        transcript_pointer.TranscriptShredded,
        transcript_multipart.InvalidMultipartTranscript,
    ):
        return False
    if written:
        invalidate_people_stats_cache(uid)
    return bool(written)


def complete_sync_processing_hold(
    uid: str,
    conversation_id: str,
    expected_revision: int | None,
    snapshot: dict | None,
    *,
    automatic: bool = True,
    firestore_client: Any = None,
) -> bool:
    """Finish a hold after Python processing. A newer append wins and keeps its quiet window."""
    client = firestore_client if firestore_client is not None else get_firestore_client()
    user_ref = client.collection('users').document(uid)
    ref = user_ref.collection('conversations').document(conversation_id)

    deletion = client.collection('account_deletions').document(uid)

    @firestore.transactional
    def finish(transaction):
        existing = ref.get(transaction=transaction).to_dict() or {}
        if not python_owns_finalization(existing):
            return False
        deleting = deletion.get(transaction=transaction)
        deletion_status = normalize_account_deletion_status(
            marker_exists=deleting.exists, raw_status=(deleting.to_dict() or {}).get('wipe_status')
        )
        if (
            account_deletion_blocks_access(deletion_status)
            or not existing
            or existing.get('deleted')
            or existing.get('sync_content_revision') != expected_revision
        ):
            return False
        updates = processing_hold.settlement_patch(
            existing,
            snapshot,
            automatic=automatic,
        )
        transaction.update(ref, updates)
        return True

    return run_transactional(client, finish)
