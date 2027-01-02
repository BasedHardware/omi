"""Atomic sync intake and conservative, speaker-independent relevance policy.
Index holds interval metadata only; Firestore retries on contention with no expiring lock."""

from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from utils.sync import processing_hold, bridge_pending
from config import batch_pipeline_ambient as ambient
from config.batch_pipeline import made_from_uploaded_words
from config.record_wal_duplicate import has_device_original, has_retained_custody
from config.recorded_time import late_audio_intake_enabled
from config.conversations_v3 import SPEECH_LANDED_FIELD
from models.conversation_continuity import DEFAULT_GAP_SECONDS
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
import time

import logging
from database.conversation_queue_flow import stage_conversation_flow
from typing import TYPE_CHECKING, Any, Callable, NamedTuple, Optional, TypeVar
from uuid import NAMESPACE_URL, uuid5

from config.conversation_smart_merge import smart_merge_flatten_chain_repair_enabled, smart_merge_flatten_enabled
from config.sync_live_dedupe import sync_live_dedupe_active_for
from config.sync_safety_wal import sync_safety_wal_enabled
from config.sync_lineage import sync_lineage_resolve_enabled
from database import recording_cuts, transcript_pointer
from database.go_conversation_purge import MAX_MERGE_HOPS, made_by_go
from database.home_feed_writer import note_stored_conversation
from database._client import firestore_document_kind, firestore_error_document_path, is_document_size_limit_error
from database.batch_account_authority_schema import account_recording_policy_denies, recording_policy_denies
from database.batch_privacy_attempt import omit_unchanged_conversation_authority
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, STRUCTURAL_REASONS
from utils.firestore_document_size import FIRESTORE_MAX_DOCUMENT_BYTES
from utils.conversations.end_checkpoint_receipt import late_tail_patch
from utils.conversations.size_limit import (
    CONVERSATION_ABSORPTION_BYTE_CAP,
    projected_document_bytes,
    projected_size_bucket,
)
from utils.conversations.summary_delivery import rearm_on_revision_change
from utils.conversations.v3 import OWNER_DELETED, quiet_server, sync_custody
from utils.conversations.v3.end_sides import ATTACH_KEY as END_CUTS_KEY, separated_by_end
from utils.observability.fallback import record_fallback
from utils.sync.size_telemetry import (
    finish_size_attempt,
    log_size_rollover,
    remember_size_payload,
    size_backstop_scope,
    size_fields,
)
from utils.conversations.word_pieces import drop_replayed_words, drop_repeated_word_runs, join_word_pieces
from utils.manual_speaker_assignments import apply_manual_assignments
from utils.capture_evidence import bounded_envelope, merge_track_receipts

from config import merge_ancestry, merge_before_processing
from config.sync_bridge_containment import CONTAINMENT_TOLERANCE_SECONDS
import config.speaker_match_scores as match_scores
from utils.conversations.fragment_visibility import is_automatic_discard, superseded_intake_discard, is_user_curated
from config.occasion_relevance import enabled as occasion_relevance_enabled
from utils.conversations.recorded_time import recorded_span, sync_recorded_end, write_span
from utils.conversations.relevance import sync_intake_decision
from utils.conversations.terminal_relevance import stamp_terminal_decision
from utils.conversations.smart_merge_policy import user_managed as _policy_user_managed
from database.conversation_idle_policy import UNDO_HIDE_REASON
from utils.sync.assignment_policy import (
    apply_idle_contribution,
    fragment_rule,
    needs_fragment_review as needs_fragment_review,
    placed_donors,
    undone_anchor,
)
from utils.batch_pipeline.live_projection import LANDING_RECEIPT, replace_record
from utils.sync.capture_repeat_evidence import capture_covered_indices
from utils.sync.clock_run import SYNC_CLOCK_RUN_FIELD
from utils.sync.live_speech_dedupe import (
    MAX_LIVE_SEGMENTS,
    append_alignment_method,
    bounded_span_seconds,
    drop_covered_repeats,
    drop_proven_exact_retries,
    measured_speech_seconds,
    pinned_audio_timeline,
    speech_overlap_seconds,
)
from utils.sync.merge_dedupe import dedupe_segments_for_merge
from utils.sync.donor_dedupe import DonorDedupe, dedupe_donor, live_reference
from utils.sync.bridge_observation import bridge_observation
from utils.sync.absorption_metrics import capture_assignment_metrics, late_upload_result
from utils.sync.assignment_telemetry import lineage_span_delta_bucket as _lineage_span_delta_bucket
from utils.sync.assignment_telemetry import created_sync_row_observation
from utils.capture.dedupe import choose_segments
from utils.capture.identity import assignment_keys_compatible, persist_identity
from utils.sync.assignment_index import AssignmentIndex
from utils.sync.live_overlap import (
    batch_target_contains,
    choose_live_overlap,
    compatible_capture,
    discoverable_live_overlap,
    live_overlap_enabled,
    span_contained,
)
from utils.sync.assignment_errors import SyncAssignmentConflict, SyncAssignmentSuperseded
from utils.sync.assignment_errors import SyncAssignmentConflictReason as Reason
from models.conversation_continuity import intervals_connect
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator

if TYPE_CHECKING:
    from google.cloud.firestore_v1 import transaction as firestore_transaction
    from google.cloud.firestore_v1.document import DocumentReference

logger = logging.getLogger(__name__)
_T = TypeVar('_T')


class SyncAssignmentDiscoveryRequired(Exception):
    """Restart read-only target rerouting with bounded live metadata hints."""


class SyncDiscoveredTargetDenied(Exception):
    """A dynamically discovered live target is denied by recording policy.

    Raised before any write, only for a caller that opted into
    ``exclude_recording_denied``; the caller reassigns without that target.
    """


# Firestore rejects any write that leaves a document above 1 MiB
# (FIRESTORE_MAX_DOCUMENT_BYTES), and a temporal merge only ever grows the
# canonical conversation. When the canonical's next write is estimated above
# this budget, the incoming chunk starts (or joins) another conversation
# instead. The estimate follows Firestore's documented storage-size rules on
# the encoded payload, so it is exact for the value types sync writes; the
# 124 KiB headroom covers the estimate's remaining blind spots (the document
# name in test doubles, SDK values without a documented size) and the few bytes
# a later dedupe-only retry adds without needing a rollover.
SYNC_CONVERSATION_BYTE_BUDGET = FIRESTORE_MAX_DOCUMENT_BYTES - 124 * 1024  # 900 KiB


def capture_mismatch(left: dict, right: dict, uid: str | None = None) -> str:
    """Which partition fields differ, using fixed tokens and no field values.

    Legacy checks match ``compatible_capture``. Serving also requires equality
    of explicit capture keys; two locked captures still match.
    """
    fields = [
        name for key, name in (('source', 'source'), ('client_device_id', 'device')) if left.get(key) != right.get(key)
    ]
    if bool(left.get('is_locked')) != bool(right.get('is_locked')):
        fields.append('lock')
    if left.get(SYNC_CLOCK_RUN_FIELD) != right.get(SYNC_CLOCK_RUN_FIELD):
        fields.append('clock')
    if not assignment_keys_compatible(left, right, uid):
        fields.append('capture_key')
    return '_'.join(fields) or 'none'


def _merged_into(cid: str | None, load: Callable, tombstoned: Callable) -> tuple[str | None, dict | None]:
    """The living conversation at the end of these redirects, or none: then the audio is matched by time alone."""
    seen: set[str] = set()
    while cid and cid not in seen and len(seen) <= MAX_MERGE_HOPS:
        seen.add(cid)
        row = load(cid)
        if tombstoned(cid):
            raise SyncAssignmentSuperseded('sync target survivor was deleted')
        if not row or not row.get('sync_merged_into'):
            return (None, None) if not row or row.get('deleted') else (cid, row)
        cid = row['sync_merged_into']
    return None, None


def interval_matches(row: dict, incoming: dict) -> bool:
    return compatible_capture(row, incoming) and intervals_connect(
        row['started_at'].timestamp(),
        row['finished_at'].timestamp(),
        incoming['started_at'].timestamp(),
        incoming['finished_at'].timestamp(),
    )


def auto_mergeable(row: dict) -> bool:
    """Only unattended sync rows may donate content or change visible identity.

    Explicit live targets retain their identity. Shared/curated/photo-bearing records
    remain intact rather than exposing private donors or orphaning user edits.
    """
    return (
        bool(row.get('sync_content_revision'))
        and not row.get('v3_derived')
        and not (
            (row.get('smart_merge') or {}).get('role') == 'survivor'
            or row.get('sync_live_target')
            or row.get('has_photos')
            or row.get('user_title')
            or row.get('starred')
            or row.get('folder_user_set')
            or row.get('sync_relevance_user_kept')
            or row.get('has_transcript_corrections')
            or row.get('visibility', 'private') not in (None, 'private')
        )
    )


def _flatten_rejected(reason: str) -> SyncAssignmentConflict:
    # ``reason`` is one of merge_ancestry's bounded constants, never row data.
    logger.warning('event=sync_ancestry_flatten outcome=rejected reason=%s', reason)
    return SyncAssignmentConflict('sync ancestry flatten rejected', subtype=Reason.ANCESTRY_FLATTEN_REJECTED)


def _smart_merge_lineage(row: dict | None) -> bool:
    return bool(row and (row.get('smart_merge') or {}).get('role') in ('donor', 'survivor'))


@dataclass
class _SizeRollover:
    trigger: str | None = None
    payload: dict | None = None
    cid: str | None = None


class _Plan(NamedTuple):
    """One complete, unwritten assignment: what the transaction would commit."""

    canonical: str
    matched: dict[str, dict[str, Any]]
    result: dict[str, Any]
    created: bool
    survivors: list[dict]
    # Indices into incoming['transcript_segments'] that this plan found new.
    kept: tuple[int, ...]
    donor_updates: dict[str, dict]
    absorption_bytes: int
    payload: dict
    ancestor_updates: dict[str, dict]
    estimated_bytes: int
    bridge: dict | None
    append_stats: dict | None = None
    custody_updates: dict[str, dict] | None = None

    @property
    def grows(self) -> bool:
        """Whether the write adds speech or absorbs another conversation."""
        return bool(self.survivors) or any(cid != self.canonical for cid in self.matched)


def _is_provably_raw_recording(row: dict[str, Any] | None) -> bool:
    return (
        isinstance(row, dict)
        and row.get('recording') is True
        and row.get('terminal_no_derived_effects') is True
        and row.get('data_protection_level') not in {'private', 'e2ee'}
        and not (row.get('backfill_superseded') or row.get('v3_backfill_run') or row.get('v3_derived'))
        and not (is_pre_pairing_quarantined(row) or row.get('dream_duplicate_of'))
        and not (row.get('deleted') or row.get(OWNER_DELETED))
    )


def assign_in_transaction(
    transaction: 'firestore_transaction.Transaction',
    user_ref: 'DocumentReference',
    incoming: dict,
    *,
    candidate_id: Optional[str] = None,
    target_id: Optional[str] = None,
    decode: Callable[[dict], dict],
    encode: Callable[[dict], dict],
    invalidate: Callable[[dict], None],
    full_ids: frozenset[str] = frozenset(),
    live_candidate_ids: tuple[str, ...] = (),
    absorbed: list[str] | None = None,
    skip_search_index_ids: list[str] | None = None,
    live_lookup_complete: bool = False,
    live_lookup_incomplete_reason: str | None = None,
    discover_on_reroute: bool = False,
    record_obligations: Callable[[], tuple[dict, ...]] | None = None,
    absorb_contained_processed_donor: bool = False,
    exclude_recording_denied: bool = False,
) -> tuple[dict, bool, list[dict]]:
    """Production transaction body; injected codecs preserve encryption in adapters.

    Every intake reads and writes the user index, even when empty, serializing absent targets.
    Legacy hints are reread here. ``absorbed`` receives only new donors, unlike cumulative ``sync_merged_from``.
    Route speech around commit-proven ``full_ids`` and rows above ``SYNC_CONVERSATION_BYTE_BUDGET``.
    The bridge's ``absorb_contained_processed_donor`` exception requires rereading both spans and
    refusing the assignment unless the explicit target still fully contains the processed donor.
    The fenced batch projector's ``exclude_recording_denied`` skips denied batch_live_v1 overlaps, donors,
    bridges and ancestry, raising SyncDiscoveredTargetDenied for a denied discovered target.
    """
    # The SDK may retry this body after contention; only its winning plan may log success.
    finish_size_attempt(logger, committed=False)
    if absorbed is not None:
        absorbed.clear()
    if skip_search_index_ids is not None:
        skip_search_index_ids.clear()
    incoming = deepcopy(incoming)
    initial_target_id = target_id
    lineage_eligible = incoming.pop('_sync_lineage_eligible', False) is True
    lineage_binding = incoming.pop('_sync_lineage_binding', None)
    late_upload = incoming.pop('_batch_late_upload', False) is True
    discovered_target = incoming.pop('_sync_discovered_target', False) is True and exclude_recording_denied
    capture_clock_shift = float(incoming.pop('_sync_capture_clock_offset', 0.0) or 0.0)
    require_live_target = incoming.pop('_batch_require_live_target', False)
    redrive_target = incoming.pop('_batch_redrive_target', False)
    record_span = incoming.pop('_batch_replace_live', None)
    record_target = redrive_target or record_span is not None
    held_accepted_at = incoming.pop('_batch_held_accepted_at', None)
    # Reliability experiment end_open_conversation: the Ends around this unit's first speech (None when off).
    end_cuts = incoming.pop(END_CUTS_KEY, None)
    collection = user_ref.collection('conversations')
    read: dict[str, dict | None] = {}

    def load(cid: str) -> dict | None:
        if cid not in read:
            ref = collection.document(cid)
            row = ref.get(transaction=transaction).to_dict()
            note_stored_conversation(transaction, ref, row)
            if row and not row.get('deleted') and isinstance(row.get('transcript_segments'), dict):
                try:
                    # Validate before canonical/candidate admission; later merge
                    # decode is too late to safely skip a deleted lake object.
                    decode(row)
                except (transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
                    row = {**row, 'deleted': True, 'transcript_segments': [], 'transcript_segments_compressed': False}
            survivor = (row or {}).get('transcript_corrections_moved_to')
            if row and survivor and not row.get('deleted') and not (cid == initial_target_id and record_target):
                # A merge has copied this row's words and will replace it. Words written now would go with it.
                # A record target stays as it is: its `merging` status already makes the unit wait.
                row = {**row, 'deleted': True, 'sync_merged_into': survivor}
            read[cid] = row
        return read[cid]

    tombstones: dict[str, bool] = {}

    def tombstoned(cid: str) -> bool:
        # Same transactional deletion authority as the batch privacy fence.
        if cid not in tombstones:
            tombstones[cid] = (
                user_ref.collection('deleted_conversations').document(cid).get(transaction=transaction).exists
            )
        return tombstones[cid]

    user_sync_enabled: list[bool] = []

    def recording_denied(row: dict | None) -> bool:
        # Same recording-policy rule as the batch privacy fence; read the user
        # document lazily only when a batch_live_v1 candidate needs account state.
        if not exclude_recording_denied or not row or row.get('record_lane_owner') != 'batch_live_v1':
            return False
        if recording_policy_denies(row, True):
            return True
        if not user_sync_enabled:
            raw_user = user_ref.get(transaction=transaction).to_dict()
            user_sync_enabled.append(
                not account_recording_policy_denies(raw_user if isinstance(raw_user, dict) else {})
            )
        return recording_policy_denies(row, user_sync_enabled[0])

    # Read the incoming key too: retries and deleted canonical anchors must never
    # overwrite a tombstone. Redirects are server-authored, not user deletions.
    flatten = smart_merge_flatten_enabled()

    own = load(incoming['id'])
    if tombstoned(incoming['id']):
        raise SyncAssignmentSuperseded('sync anchor was deleted')
    if own and own.get('deleted') and not own.get('sync_merged_into'):
        if flatten and (own.get('smart_merge') or {}).get('role') == 'donor':
            raise SyncAssignmentConflict(
                'smart merge donor tombstone lacks a redirect', subtype=Reason.DONOR_TOMBSTONE_NO_REDIRECT
            )
        raise SyncAssignmentSuperseded('sync anchor was deleted')

    def resolve(cid: str | None, *, one_hop: bool = False) -> tuple[str | None, dict | None]:
        row = load(cid) if cid else None
        seen = set()
        has_smart_state = False
        while row and row.get('sync_merged_into'):
            if tombstoned(row['id']):
                raise SyncAssignmentSuperseded('sync capture lineage was deleted')
            if row['id'] in seen:
                raise SyncAssignmentConflict('sync redirect cycle', subtype=Reason.REDIRECT_CYCLE)
            has_smart_state = has_smart_state or (one_hop and _smart_merge_lineage(row))
            seen.add(row['id'])
            redirect_id: str = row['sync_merged_into']
            cid, row = redirect_id, load(redirect_id)
            has_smart_state = has_smart_state or (one_hop and _smart_merge_lineage(row))
            if has_smart_state and (len(seen) > 1 or (row and row.get('sync_merged_into') and row['id'] not in seen)):
                raise SyncAssignmentConflict(
                    'sync redirect chain exceeds one hop', subtype=Reason.REDIRECT_CHAIN_TOO_LONG
                )
        if cid and tombstoned(cid):
            raise SyncAssignmentSuperseded('sync capture lineage was deleted')
        if seen and (not row or row.get('deleted') or (has_smart_state and row.get('discarded'))):
            raise SyncAssignmentSuperseded('sync capture lineage was deleted')
        return cid, row

    # Check retry lineage independently of client hints: changing a target must
    # never allow an absorbed chunk to resurrect its user-deleted survivor.
    own_id, own_anchor = resolve(incoming['id'], one_hop=flatten)
    target = load(target_id) if target_id else None
    if target_id and tombstoned(target_id):
        raise SyncAssignmentSuperseded('sync target was deleted')
    if require_live_target and target_id and target is None:
        # WAL can finish before listen creates its explicitly named row. A new
        # timestamp anchor here becomes a twin when listen later persists. The
        # already-read target document fences concurrent create on replay.
        raise SyncAssignmentConflict('batch live target not persisted', subtype=Reason.LIVE_TARGET_NOT_PERSISTED)
    if redrive_target:
        # Release is a scheduling hint. Recheck lifecycle under the very
        # transaction that appends, including a discard racing the release.
        if not target:
            raise SyncAssignmentConflict('record target missing', subtype=Reason.RECORD_TARGET_MISSING)
        if target.get('deleted'):
            raise SyncAssignmentSuperseded('sync target was deleted')
        if target.get('discarded') and (record_span is None or not is_automatic_discard(target)):
            raise SyncAssignmentConflict('record target discarded', subtype=Reason.RECORD_TARGET_DISCARDED)
        if target.get('status') != 'completed':
            raise SyncAssignmentConflict('record finalize still pending', subtype=Reason.RECORD_FINALIZE_PENDING)
        if target.get('uses_custom_stt') or target.get('data_protection_level', 'enhanced') not in {
            'standard',
            'enhanced',
        }:
            raise SyncAssignmentConflict('record privacy changed', subtype=Reason.RECORD_PRIVACY_CHANGED)
    replacement = None
    if record_span is not None:
        if not target or not target_id:
            raise SyncAssignmentConflict('record target missing', subtype=Reason.RECORD_TARGET_MISSING)
        current = decode(target)
        if made_from_uploaded_words(current) and not incoming['transcript_segments']:
            # The person's client sent these words. A silent recording that arrives later does not remove them.
            record_span = {**record_span, 'preserve_existing': True}
        obligations = record_obligations() if current.get('discarded') and record_obligations is not None else ()
        result, survivors = replace_record(current, incoming, record_span, obligations=obligations)
        result['id'] = target_id  # Offload must use the document path even if the stored id is stale.
        apply_idle_contribution(result, incoming, [current], survivors)
        if result.get('transcript_segments') != current.get('transcript_segments'):
            rearm_on_revision_change(current, result)
            quiet_server.announce_new_words(result)
            if current.get('recording'):
                # v3: the landing time commits with the appended speech.
                result[SPEECH_LANDED_FIELD] = datetime.now(timezone.utc)
        invalidate(result)
        encoded = encode(result)
        omit_unchanged_conversation_authority(encoded, target)
        estimated = _stored_document_bytes(collection.document(target_id), encoded, target, invalidate)
        remember_size_payload(target_id, result)
        full = target_id in full_ids or estimated > SYNC_CONVERSATION_BYTE_BUDGET
        has_transcript = current.get('transcript_segments') and current.get('record_projection_revision')
        if record_span.get('preserve_existing') and not incoming['transcript_segments'] and (full or has_transcript):
            # A silent partial must not redo or drop existing notes, or create a second row
            # beside a full one. Readers wait for the first
            # projection receipt: write only that, unless a commit was already refused.
            if target_id not in full_ids and not current.get('record_projection_revision'):
                receipt = {key: result[key] for key in LANDING_RECEIPT if key in result}
                transaction.update(collection.document(target_id), receipt)
                current.update(receipt)
            current['id'] = target_id
            current['_sync_lineage_repeat_only'] = True
            current['_sync_projected_size_bucket'] = projected_size_bucket(estimated)
            return current, False, []
        if not survivors and is_automatic_discard(target):
            if target_id in full_ids or estimated > SYNC_CONVERSATION_BYTE_BUDGET:
                # Rollover would replan an empty set beside the hidden row; keep the hold.
                raise SyncAssignmentConflict('record target discarded', subtype=Reason.RECORD_TARGET_DISCARDED)
            if len(result.get('transcript_segments') or []) == len(current.get('transcript_segments') or []):
                # No text landed or left, so the automatic verdict stands: skip the relevance rerun.
                result['_sync_lineage_repeat_only'] = True
        if target_id not in full_ids and estimated <= SYNC_CONVERSATION_BYTE_BUDGET:
            transaction.update(collection.document(target_id), encoded)
            result['_sync_projected_size_bucket'] = projected_size_bucket(estimated)
            return result, False, survivors
        replacement = _Plan(
            target_id,
            {target_id: target},
            result,
            False,
            survivors,
            tuple(range(len(incoming['transcript_segments']))),
            {},
            estimated,
            encoded,
            {},
            estimated,
            None,
        )
    index = AssignmentIndex(transaction, user_ref)
    redirected = False
    if flatten:
        if target and target.get('sync_merged_into'):
            redirect_id = target['sync_merged_into']
            nxt = load(redirect_id)
            smart_lineage = _smart_merge_lineage(target) or _smart_merge_lineage(nxt)
            if smart_lineage:
                if redirect_id == target_id:
                    raise SyncAssignmentConflict('sync redirect cycle', subtype=Reason.REDIRECT_CYCLE)
                if nxt and nxt.get('sync_merged_into'):
                    raise SyncAssignmentConflict(
                        'sync redirect chain exceeds one hop', subtype=Reason.REDIRECT_CHAIN_TOO_LONG
                    )
                if not nxt or nxt.get('deleted') or nxt.get('discarded'):
                    raise SyncAssignmentSuperseded('sync target survivor was deleted')
                target_id, target = redirect_id, nxt
                redirected = True
        elif target and target.get('deleted') and (target.get('smart_merge') or {}).get('role') == 'donor':
            raise SyncAssignmentConflict(
                'smart merge donor tombstone lacks a redirect', subtype=Reason.DONOR_TOMBSTONE_NO_REDIRECT
            )
    elif target and target.get('deleted') and (target.get('smart_merge') or {}).get('role') == 'donor':
        # A live conversation folded into its predecessor (database/smart_merge.py)
        # redirects its late repair audio to the survivor; temporal fallback would
        # recreate the donor as a duplicate row. A deleted survivor supersedes it.
        target_id, target = resolve(target_id)
    if target and target.get('sync_merged_into'):
        # Merged by a person or by an earlier sync. Its audio belongs to the living conversation, if it is from that time.
        target_id, target = _merged_into(target_id, load, tombstoned)
        if target and not interval_matches(target, incoming):
            target_id, target = None, None

    if discovered_target and target and recording_policy_denies(target, True):
        # A dynamically discovered live target (never an explicit intake target)
        # denied by its own fields: the caller reassigns without it. This costs
        # no read; an account-level denial surfaces from the fence below.
        raise SyncDiscoveredTargetDenied()
    explicit_target_ids = (
        frozenset() if discovered_target else frozenset(cid for cid in (initial_target_id, target_id) if cid)
    )

    # Discovery is a hint only. Re-read every candidate under the same
    # transaction as the append, so deletion, lifecycle and provenance win.
    temporal_live = False
    if not target_id and live_candidate_ids and live_overlap_enabled():
        live_rows = [
            row
            for cid in live_candidate_ids
            if (row := load(cid)) and cid not in full_ids and not tombstoned(cid) and not recording_denied(row)
        ]
        live_id = choose_live_overlap(live_rows, incoming, uid=user_ref.id)
        if live_id:
            target_id, target = live_id, load(live_id)
            temporal_live = True
    if target_id and tombstoned(target_id):
        raise SyncAssignmentSuperseded('sync target survivor was deleted')
    target_hint = target_id
    if target_id and own_anchor and own_id != target_id and own_anchor.get('manual_speaker_assignments'):
        raise SyncAssignmentSuperseded('sync anchor has manual speaker assignments')
    target_recorded_span = (
        recorded_span(target['started_at'], decode(target).get('transcript_segments') or [])
        if late_audio_intake_enabled() and target
        else None
    )
    target_recorded_start = target_recorded_span[0] if target_recorded_span else (target or incoming)['started_at']
    stale_empty_target = bool(
        late_audio_intake_enabled()
        and target
        and target.get('status') == 'in_progress'
        and not is_user_curated(target)
        and target.get('created_at')
        and (target['created_at'] - incoming['finished_at']).total_seconds() > DEFAULT_GAP_SECONDS
        and target_recorded_span is None
    )
    if target and (
        not batch_target_contains(target, incoming)
        or late_audio_intake_enabled()
        and (
            stale_empty_target
            or incoming['finished_at'] < target_recorded_start - timedelta(seconds=DEFAULT_GAP_SECONDS)
        )
    ):
        # A phone's current socket/WAL stamp cannot own audio recorded before
        # that generation existed. Let ordinary recorded-time assignment group
        # the historical batch; never stretch the live row across upload delay.
        target_id, target = None, None
        record_fallback(
            component='sync_dispatch',
            from_mode='explicit_target',
            to_mode='temporal_assignment',
            reason='policy',
            outcome='recovered',
            log=logger,
        )
    if target and not target.get('deleted'):
        # Explicit capture proof is authoritative even before live STT produced
        # words. Only timestamp hints must exclude live-owned rows.
        mismatch = capture_mismatch(target, incoming, user_ref.id)
        if mismatch != 'none':
            if redirected:
                raise SyncAssignmentConflict('sync target provenance mismatch', subtype=Reason.PROVENANCE_MISMATCH)
            logger.warning(
                'event=sync_assignment_target outcome=%s mismatch=%s',
                'temporal_recovery',
                mismatch,
            )
            record_fallback(
                component='sync_dispatch',
                from_mode='explicit_target',
                to_mode='temporal_assignment',
                reason='policy',
                outcome='degraded',
                log=logger,
            )
            target_id, target = None, None
    else:
        # Missing/tombstoned explicit targets fall back to temporal assignment.
        # The independent retry-lineage check above still fences user deletion.
        # A hard-deleted target leaves no row; its tombstone is the user's word.
        if target_id and target is None and tombstoned(target_id):
            raise SyncAssignmentSuperseded('sync target was deleted')
        target_id, target = None, None
    if target_hint and not target_id and lineage_eligible and sync_lineage_resolve_enabled():
        if discover_on_reroute:
            # The explicit target was rejected. Restart outside the transaction
            # for bounded metadata discovery, then recheck every caller fence.
            raise SyncAssignmentDiscoveryRequired()
        # Observation only: these hints never participate in target selection.
        for cid in live_candidate_ids:
            load(cid)
    stamp_fallback_live = bool(
        lineage_binding == 'stamp_fallback'
        and target_id
        and target is not None
        and sync_live_dedupe_active_for(user_ref.id)
    )
    anchor_mismatch = capture_mismatch(own_anchor, incoming, user_ref.id) if own_anchor else 'none'
    if anchor_mismatch != 'none':
        logger.warning('event=sync_assignment_target outcome=anchor_rejected mismatch=%s', anchor_mismatch)
        # The stored retry anchor changed source, device or lock state since it
        # was written. It can no longer match temporally, so continuing would
        # replace it with a new row. An unchanged anchor (locked or not) is a
        # plain retry and deduplicates below.
        raise SyncAssignmentConflict('sync anchor provenance mismatch', subtype=Reason.PROVENANCE_MISMATCH)

    live_stats: Optional[dict] = None
    privacy_excluded: frozenset[str] = frozenset()
    privacy_excluded_reason: str = BatchPrivacyReason.CONVERSATION_DELETED.value
    custody_card_reads: set[str] = set()

    def custody_card(cid: str) -> dict | None:
        if cid not in custody_card_reads and len(custody_card_reads) >= sync_custody.MAX_CLAIMS:
            raise sync_custody.CustodyBlocked('card_read_budget')
        custody_card_reads.add(cid)
        if tombstoned(cid):
            return None
        raw = load(cid)
        if not raw or not raw.get('v3_derived') or raw.get('deleted'):
            return None
        try:
            return decode(raw)
        except (ValueError, TypeError, transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
            raise sync_custody.CustodyBlocked('card_unavailable') from None

    def plan(
        excluded: frozenset[str],
        segment_indices: tuple[int, ...],
        *,
        isolated_id: str | None = None,
        speech_interval: bool = False,
        custody_anchor: str | None = None,
    ) -> _Plan:
        """Choose, merge and encode without writing; ``excluded`` rows stay untouched.

        An excluded conversation is never this chunk's target, donor or bridge,
        and every fence below re-runs without it.
        """
        nonlocal live_stats
        plan_target_id = target_id if not isolated_id and target_id not in excluded else None
        plan_target = target if plan_target_id else None
        if not isolated_id and own_anchor and not auto_mergeable(own_anchor) and own_id != plan_target_id:
            raise SyncAssignmentSuperseded('sync anchor is user managed')

        if plan_target_id and own_anchor and own_id != plan_target_id and own_anchor.get('manual_speaker_assignments'):
            raise SyncAssignmentSuperseded('sync anchor has manual speaker assignments')

        receipt_owner = (
            plan_target_id
            or custody_anchor
            or (own_id if not isolated_id and own_anchor and own_anchor.get('manual_speaker_assignments') else None)
        )
        matched = {}
        extent = deepcopy(incoming)
        if speech_interval and segment_indices:
            # Fresh size rows own only this part's speech interval.
            selected = [incoming['transcript_segments'][i] for i in segment_indices]
            extent['started_at'] = incoming['started_at'] + timedelta(seconds=min(s['start'] for s in selected))
            extent['finished_at'] = incoming['started_at'] + timedelta(seconds=max(s['end'] for s in selected))
        recorded_input_finish = extent['finished_at']
        own_extent = {**extent}
        if plan_target_id and plan_target:
            matched[plan_target_id] = plan_target
            target_span = (
                recorded_span(plan_target['started_at'], decode(plan_target).get('transcript_segments') or [])
                if late_audio_intake_enabled()
                else None
            )
            if late_audio_intake_enabled():
                # An empty live stub's wall-clock end proves no recorded speech.
                # A populated target contributes its placed span, never its old
                # processing-time end, to temporal candidate discovery.
                if target_span:
                    extent['started_at'] = min(extent['started_at'], target_span[0])
                target_end = sync_recorded_end(plan_target, target_span)
                if target_end:
                    extent['finished_at'] = max(extent['finished_at'], target_end)
            else:
                extent['started_at'] = min(extent['started_at'], plan_target['started_at'])
                extent['finished_at'] = max(extent['finished_at'], plan_target['finished_at'])
        while True:
            if isolated_id:
                # Preserve only this input, with no inherited donor content or
                # ancestry. The stable key makes a lost reply replayable.
                ids = {isolated_id}
            else:
                ids = {row['id'] for row in index.read(extent) if interval_matches(row, extent)}
                ids.update(cid for cid in (candidate_id, incoming['id'], own_id, target_hint) if cid)
            ids -= excluded
            before = len(matched)
            candidates = []
            for cid in sorted(ids - matched.keys()):
                raw = load(cid)
                if (
                    raw
                    and not raw.get('deleted')
                    and not tombstoned(cid)
                    and interval_matches(raw, extent)
                    and assignment_keys_compatible(raw, incoming, user_ref.id)
                ):
                    # Live and user-managed rows can only be explicit targets.
                    if not auto_mergeable(raw) and cid != plan_target_id:
                        continue
                    # Privacy-denied batch_live_v1 rows must never be merged into or absorbed as donors.
                    if cid not in (plan_target_id, own_id) and recording_denied(raw):
                        continue
                    # Reliability experiment end_open_conversation: a recording row stays on one side of
                    # every End. A row found by time or hint that began on the other side of an End from
                    # this unit is left alone, so the unit starts (or joins) a row on its own side. The
                    # unit's own row and an explicit target keep their place.
                    if cid not in (own_id, plan_target_id, target_hint) and separated_by_end(
                        raw.get('started_at'), end_cuts
                    ):
                        continue
                    if plan_target and not batch_target_contains(plan_target, decode(raw)):
                        continue
                    candidates.append((cid, raw))
            if receipt_owner is None:
                labeled = [(cid, raw) for cid, raw in candidates if raw.get('manual_speaker_assignments')]
                if labeled:
                    receipt_owner = min(labeled, key=lambda item: (item[1]['started_at'], item[0]))[0]
            for cid, raw in candidates:
                # Excluded receipts must not extend the search or survivor's timestamps.
                if raw.get('manual_speaker_assignments') and cid != receipt_owner:
                    continue
                matched[cid] = raw
                extent['started_at'] = min(extent['started_at'], raw['started_at'])
                extent['finished_at'] = max(extent['finished_at'], raw['finished_at'])
            if len(matched) == before:
                break

        canonical = (
            isolated_id
            or plan_target_id
            or (receipt_owner if receipt_owner in matched else None)
            or (min(matched, key=lambda cid: (matched[cid]['started_at'], cid)) if matched else incoming['id'])
        )
        processed_ids = {cid for cid, raw in matched.items() if merge_before_processing.already_processed(raw)}
        if absorb_contained_processed_donor and plan_target_id and own_id in processed_ids and own_id != canonical:
            # The bridge proved containment on its own read. Re-prove it on the
            # rows this transaction will actually merge; a donor that grew past
            # the target is refused whole, never partially merged. This runs
            # regardless of the merge-before-processing flag: the absorb flag
            # alone authorizes the irreversible merge, so it cannot depend on a
            # second gate to re-check containment.
            donor_row = decode(own_anchor) if own_anchor is not None else incoming
            target_row = decode(plan_target) if plan_target is not None else None
            if target_row is None or not span_contained(
                donor_row, target_row, tolerance_seconds=CONTAINMENT_TOLERANCE_SECONDS
            ):
                raise SyncAssignmentConflict(
                    'contained donor span changed', subtype=Reason.CONTAINED_DONOR_NOT_CONTAINED
                )
        if merge_before_processing.enabled():
            if not plan_target_id and not receipt_owner and processed_ids:
                # Completed notes are never a donor. Parent: the retry anchor, else the earliest one this audio touches.
                near = {cid for cid in processed_ids if interval_matches(matched[cid], own_extent)} or processed_ids
                canonical = (
                    own_id
                    if own_id is not None and own_id in processed_ids
                    else min(near, key=lambda cid: (matched[cid]['started_at'], cid))
                )
            protected_donors = processed_ids - {canonical}
            if absorb_contained_processed_donor and plan_target_id and own_id in protected_donors:
                protected_donors = protected_donors - {own_id}
            if protected_donors:
                # Replan from the incoming interval, so excluded processed rows
                # cannot bridge to otherwise disconnected raw candidates.
                return plan(
                    excluded | protected_donors,
                    segment_indices,
                    isolated_id=isolated_id,
                    speech_interval=speech_interval,
                    custody_anchor=custody_anchor,
                )
        if kept := {cid for cid, raw in matched.items() if cid != canonical and has_device_original(raw)}:
            # A conversation with archived phone audio stays where it is; this audio still lands. A retry already
            # held by such a conversation goes back to it.
            return plan(
                excluded | (matched.keys() - {own_id} if own_id in kept else kept),
                segment_indices,
                isolated_id=isolated_id,
                speech_interval=speech_interval,
                custody_anchor=custody_anchor,
            )
        if undone_anchor(matched, incoming, own_id):
            raise SyncAssignmentSuperseded('sync anchor was undone')
        if placed := placed_donors(matched, canonical, incoming):
            # A placed row's quiet speech never folds into a row without its mark (missing-target placement).
            return plan(
                excluded | placed,
                segment_indices,
                isolated_id=isolated_id,
                speech_interval=speech_interval,
                custody_anchor=custody_anchor,
            )
        if canonical in privacy_excluded:
            # No safe alternative to the rejected retry owner. Do not overwrite
            # it as a "new" row after removing it from the match set.
            raise BatchPrivacyBlocked(privacy_excluded_reason, conversation_id=canonical)
        current = matched.get(canonical)
        created = current is None
        if isolated_id and created and load(isolated_id) is not None:
            raise SyncAssignmentConflict(
                'isolated privacy target is not appendable', subtype=Reason.PROVENANCE_MISMATCH
            )
        if created and (canonical in excluded or (load(canonical) or {}).get('home_hidden_reason') == UNDO_HIDE_REASON):
            raise SyncAssignmentSuperseded('sync anchor was undone')
        if created and tombstoned(canonical):
            # User deletion hard-deletes the row, so `own` cannot fence it. A
            # re-upload segmented like the original reproduces the deleted
            # conversation's deterministic ID; never recreate it.
            raise SyncAssignmentSuperseded('sync anchor was deleted')
        records = [decode(raw) for _, raw in sorted(matched.items())]
        result = deepcopy(next((row for row in records if row['id'] == canonical), records[0] if records else incoming))
        if incoming.get('capture_time_trust') == 'untrusted':
            result['capture_time_trust'] = 'untrusted'
        try:
            contributions = [r for record in records for r in record.get(match_scores.FIELD) or []]
            if contributions:
                result[match_scores.FIELD] = match_scores.merge(None, contributions)
        except Exception:
            # Preserve the canonical's existing blob; skip only the donor merge.
            match_scores.record_failure(logger, reason='malformed_doc')
        result['id'] = canonical
        smart_live_target = bool(plan_target and (plan_target.get('smart_merge') or {}).get('role') == 'survivor')
        result['sync_live_target'] = bool(
            plan_target
            and (
                plan_target.get('sync_live_target') or smart_live_target or not plan_target.get('sync_content_revision')
            )
        )
        if not result['sync_live_target']:
            result['created_at'] = extent['started_at']
        capture_start = extent['started_at']
        pinned_live_origin = bool(result['sync_live_target'] and plan_target)
        if pinned_live_origin and plan_target:
            # Live keeps emitting offsets against its cached started_at even
            # when audio-timeline v2 is disabled. Adoption must pin that origin.
            # Rebasing the row on an early safety WAL would move all future live
            # words. Preserve the pin and represent buffered pre-pin speech with
            # its exact (possibly negative) relative offset instead.
            capture_start = plan_target['started_at']
        origin = capture_start.timestamp()
        # Freeze the independently decoded live transcript/evidence before any
        # donor or fresh-intake receipts can enter the survivor.
        live_row = next((row for row in records if row['id'] == canonical), None)
        observe_bridge = sync_live_dedupe_active_for(user_ref.id)
        donor_policy = bool(live_row is not None and live_reference(live_row) and observe_bridge)
        reference = deepcopy(live_row or result) if observe_bridge else {}
        transfers = []
        existing = []
        allocator = ConversationSpeakerIdAllocator()
        allocator.hydrate(result.get('transcript_segments', []) if current else [])
        for row in sorted(records, key=lambda row: row['id'] != canonical):
            new = deepcopy(row.get('transcript_segments', []))
            for segment in new:
                if row['id'] == canonical and not result['sync_live_target'] and not segment.get('speaker_id_scope'):
                    # A pre-scope sync survivor is still audio-aligned. Leave its
                    # visible ID intact (manual receipts may name it), but give
                    # conversation resolution the provenance it needs.
                    segment['speaker_id_scope'] = f"legacy-conversation:{row['id']}:{segment.get('speaker_id')}"
                segment['timestamp'] = row['started_at'].timestamp() + segment['start']
                duration = segment['end'] - segment['start']
                segment['start'] = segment['timestamp'] - origin
                segment['end'] = segment['start'] + duration
            if donor_policy and row['id'] != canonical:
                # Do not run legacy range-only suppression or capture-refactor
                # overrides over retained, unproven speech in this cohort.
                report = dedupe_donor(new, row, reference)
                retained = report.kept
            else:
                # refactor: superseded by utils.capture.dedupe when CAPTURE_COVERAGE_MODE=serve
                retained = dedupe_segments_for_merge(origin, existing, new, text_match_slop_seconds=0)
                retained = choose_segments(
                    user_ref.id,
                    'bridge',
                    existing,
                    new,
                    retained,
                    incoming_row=row,
                    reference_row=result,
                )
                report = DonorDedupe(retained)
            if observe_bridge and row['id'] != canonical:
                transfers.append((new, report))
            if row['id'] != canonical:
                for segment in retained:
                    if not segment.get('speaker_id_scope'):
                        segment['speaker_id_scope'] = f"legacy-conversation:{row['id']}:{segment.get('speaker_id')}"
                    allocator.assign(segment)
            existing += retained
        bridge = (
            bridge_observation(
                reference,
                transfers,
                operation='assignment',
                target_kind='live' if live_reference(reference) else 'sync',
            )
            if transfers
            else None
        )
        new = [deepcopy(incoming['transcript_segments'][i]) for i in segment_indices]
        for segment in new:
            segment['timestamp'] = incoming['started_at'].timestamp() + segment['start']
        indexed_new = list(zip(segment_indices, new))
        live_row = next((row for row in records if row['id'] == canonical), None)
        fleet_live_dedupe = bool(result['sync_live_target'] and sync_safety_wal_enabled())
        live_dedupe = bool(
            plan_target is not None
            and canonical == plan_target_id
            and live_row is not None
            and result['sync_live_target']
            and sync_live_dedupe_active_for(user_ref.id)
        )
        survivors = new
        verified: frozenset[int] = frozenset()
        if live_dedupe and plan_target is not None and live_row is not None:
            verified = capture_covered_indices(
                new,
                incoming.get('capture_evidence'),
                live_row.get('capture_evidence'),
            )
            lexical_kept, dedupe_report = drop_covered_repeats(
                new,
                live_row.get('transcript_segments', []),
                live_origin=plan_target['started_at'].timestamp(),
                live_pinned=pinned_audio_timeline(plan_target.get('audio_timeline')),
                verified_capture_indices=verified,
            )
            live_origin = plan_target['started_at'].timestamp()
            raw_live_segments = live_row.get('transcript_segments') or []
            if len(raw_live_segments) > MAX_LIVE_SEGMENTS:
                survivors, exact_retries, sync_retry = list(lexical_kept), 0, False
            else:
                live_stored = [
                    dict(segment, timestamp=live_origin + segment['start'])
                    for segment in raw_live_segments
                    if isinstance(segment.get('start'), (int, float))
                ]
                lexical_kept_ids = {id(segment) for segment in lexical_kept}
                survivors, exact_retries, sync_retry = drop_proven_exact_retries(
                    [(index, segment) for index, segment in enumerate(new) if id(segment) in lexical_kept_ids],
                    live_stored,
                    verified_indices=verified,
                )
            live_stats = {
                'report': dedupe_report,
                'exact_retries': exact_retries,
                'sync_retry': sync_retry,
            }
        if (
            live_dedupe
            and live_row is not None
            and live_row.get('record_lane_owner') == 'batch_live_v1'
            and live_row.get('record_projection_revision')
        ):
            # A sync unit can arrive after the final record transcript. The
            # frame-proof-only fresh path abstains on legacy receipts; apply
            # the same conservative lexical rule as stored donor transfer.
            batch_repeats = dedupe_donor(survivors, incoming, live_row)
            survivors = batch_repeats.kept
            if live_stats is not None:
                report = live_stats['report']
                report['dropped_segments'] += batch_repeats.capture + batch_repeats.lexical
                report['methods'].extend(
                    ['source_frame_lexical'] * batch_repeats.capture + ['lexical'] * batch_repeats.lexical
                )
                if batch_repeats.capture or batch_repeats.lexical:
                    methods = set(report['methods'])
                    report['alignment_method'] = next(iter(methods)) if len(methods) == 1 else 'mixed'
                live_stats['exact_retries'] += batch_repeats.exact_retry
        if fleet_live_dedupe or not live_dedupe:
            # Compose the cohort contract with the shipped fleet matcher:
            # capture-proven lexical drops and exact retries run first, then
            # fleet fuzzy dedupe sees only their survivors.
            survivors = dedupe_segments_for_merge(
                origin,
                existing,
                survivors,
                fuzzy_live_overlap=fleet_live_dedupe,
                text_match_slop_seconds=(
                    60
                    if fleet_live_dedupe
                    else (
                        600
                        if plan_target and (smart_live_target or not plan_target.get('sync_content_revision'))
                        else 0
                    )
                ),
                # A bound safety WAL can mix one duplicate with genuinely new speech.
                # Near-exact text, duration, and time are enough to drop that one line;
                # broader clock-offset matches still require the batch gate.
                single_match_slop_seconds=2 if plan_target and result['sync_live_target'] else 0,
            )
        if not live_dedupe:
            # Capture-refactor serving proposals must not override the
            # admitted lineage contract's lexical abstention.
            survivors = choose_segments(
                user_ref.id,
                'incoming',
                existing,
                new,
                survivors,
                incoming_row=incoming,
                reference_row=live_row or result,
                conversation_rows=records,
                proof=capture_covered_indices,
            )
        survivors = drop_repeated_word_runs(
            existing, drop_replayed_words(existing, survivors, clock='timestamp'), clock='timestamp'
        )
        append_stats = None
        if (
            live_row is not None
            and result['sync_live_target']
            and (fleet_live_dedupe or live_dedupe or (lineage_eligible and sync_lineage_resolve_enabled()))
        ):
            # Observe the final survivors regardless of the dedupe policy.
            # The reference predates both fresh speech and donor consolidation.
            appended = measured_speech_seconds(survivors)
            append_stats = {
                'appended_seconds': appended,
                'dropped_as_repeat_seconds': max(0.0, bounded_span_seconds(new) - bounded_span_seconds(survivors)),
                'alignment_method': (
                    append_alignment_method(live_stats['report'], live_stats['exact_retries'])
                    if live_dedupe and live_stats is not None
                    else 'none'
                ),
                'repeat_only': not survivors,
                'lineage_admitted': bool(observe_bridge or (lineage_eligible and sync_lineage_resolve_enabled())),
            }
            if (
                late_upload
                and exclude_recording_denied
                and live_dedupe
                and live_row.get('record_lane_owner') == 'batch_live_v1'
                and live_row.get('record_projection_revision')
                and len(new) == len(incoming['transcript_segments']) == 1
            ):
                # An observation must never abort the transaction.
                with suppress(Exception):
                    append_stats['late_upload'] = late_upload_result(
                        new[0],
                        live_row,
                        kept=bool(survivors),
                        bound=initial_target_id == canonical and lineage_binding in ('bound', 'stamp_overridden'),
                        covered=0 in verified,
                    )
            append_stats['appended_seconds_overlapping_live'] = speech_overlap_seconds(
                survivors,
                live_row.get('transcript_segments') or [],
                live_origin=live_row['started_at'].timestamp(),
                live_pinned=pinned_audio_timeline(live_row.get('audio_timeline')),
            )
        surviving = {id(segment) for segment in survivors}
        kept = tuple(i for i, segment in indexed_new if id(segment) in surviving)
        for segment in survivors:
            allocator.assign(segment)
        segments = existing + deepcopy(survivors)
        segments.sort(key=lambda s: (s['timestamp'], s['end'] - s['start'], s.get('text', '')))
        for segment in segments:
            duration = segment['end'] - segment['start']
            segment['start'] = segment.pop('timestamp') - origin
            segment['end'] = segment['start'] + duration
            if pinned_live_origin and segment['start'] < 0:
                # Speech before the live first-audio pin stays in the transcript,
                # but released clients cannot seek negative v2 offsets. Do not
                # claim playback alignment for that line.
                segment['audio_alignment'] = 'unplaced'
                segment['audio_capture_run'] = None
        receipt = result.get('manual_speaker_assignments') or {}
        # Capture receipts name segment IDs, so a batch that carries them keeps its pieces.
        segments = join_word_pieces(
            segments,
            joinable_ids=(
                set() if incoming.get('capture_evidence') else {str(segment.get('id')) for segment in survivors}
            ),
            protected_ids=set(receipt.get('segments') or ()),
        )
        result.update(
            started_at=capture_start,
            finished_at=extent['finished_at'],
            transcript_segments=apply_manual_assignments(segments, receipt),
        )
        if late_audio_intake_enabled():
            merged_span = recorded_span(capture_start, segments)
            proven_ends = [recorded_input_finish]
            if merged_span:
                proven_ends.append(merged_span[1])
            for record in records:
                end = sync_recorded_end(record, None)
                if end is not None:
                    proven_ends.append(end)
            result['sync_recorded_end_at'] = result['finished_at'] = max(proven_ends)
        if incoming.get('capture_evidence') is not None:
            contributors = [row.get('capture_evidence') or {} for row in records] + [incoming['capture_evidence']]
            mapped = [receipt for item in contributors for receipt in item.get('receipts') or []]
            if mapped:
                combined = merge_track_receipts([], mapped)
                if any(
                    item.get('capability') != 'source_position' or item.get('coverage') == 'incomplete'
                    for item in contributors
                ):
                    combined['coverage'] = 'incomplete'
                result['capture_evidence'] = bounded_envelope(combined)
            else:
                result['capture_evidence'] = incoming['capture_evidence']
        if donor_policy and transfers and (reference.get('capture_evidence') or {}).get('origin') == 'live':
            # Sync receipt aggregation must not replace live's committed runs.
            result['capture_evidence'] = deepcopy(reference['capture_evidence'])
        persist_identity(user_ref.id, result, incoming, live_row)
        result['has_content'] = bool(segments)
        result['sync_content_revision'] = max([row.get('sync_content_revision') or 0 for row in records] + [0]) + 1
        apply_idle_contribution(result, incoming, records, survivors)
        if survivors and ambient.CLOCK in incoming:
            # A late append must not replace the admission clock for newer speech.
            clocks = [ambient.source_clock(r) for r in [incoming, *records]]
            result[ambient.CLOCK] = max((c for c in clocks if c), key=lambda clock: clock['end'], default=None)
        if processing_hold.enabled() and result.get('processing_tier') != 'historical':
            result[processing_hold.FIELD] = processing_hold.activity_patch(
                result,
                time.time(),
                clock_offset=capture_clock_shift,
                owns_end=recorded_input_finish >= result['finished_at'],
            )
        verdict, rule = fragment_rule(segments)
        curated = is_user_curated(result)
        result['sync_relevance'] = (
            'review' if not curated and (not segments or needs_fragment_review(segments)) else 'keep'
        )
        # Discard is a recoverable list filter, never a deletion of captured speech.
        # Meaningful later intake automatically promotes the complete recording.
        result['discarded'] = bool(
            verdict == 'discard'
            and not occasion_relevance_enabled()
            and getattr(result.get('status'), 'value', result.get('status')) == 'completed'
            and not curated
        )
        if result['discarded']:
            result['relevance_decision'] = sync_intake_decision(rule)
        elif superseded_intake_discard(result, bool(survivors or transfers)):
            result['relevance_decision'] = None
        elif created and not result.get('relevance_decision'):
            # A new row never leaves intake without an explicit decision, but
            # merged rows keep whatever the retention/promotion machinery
            # decided for them: a transport replay retains its assessed
            # verdict, and a promotion deliberately clears the receipt.
            stamp_terminal_decision(result, path='sync_intake')
        result['is_locked'] = bool(incoming.get('is_locked'))
        # As in a merge, a conversation Go made keeps the stricter setting.
        result['private_cloud_sync_enabled'] = bool(incoming.get('private_cloud_sync_enabled')) or any(
            row.get('private_cloud_sync_enabled') and not made_by_go(row) for row in records
        )
        # A codec must never be downgraded when bridge donors have mixed protection.
        result['data_protection_level'] = (
            'enhanced'
            if any((row.get('data_protection_level') or 'enhanced') == 'enhanced' for row in [incoming, *records])
            else incoming['data_protection_level']
        )
        ancestor_updates: dict[str, dict] = {}
        flatten_donors = (
            {cid: raw for cid, raw in matched.items() if cid != canonical} if flatten and smart_live_target else {}
        )
        if flatten_donors:
            survivor_row = dict(current or {}, id=canonical)
            reason, union_ids = merge_ancestry.ancestry_union(survivor_row, flatten_donors)
            if reason is not None:
                raise _flatten_rejected(reason)
            ancestor_rows = {aid: load(aid) for aid in union_ids if aid not in flatten_donors}
            reason, union, ancestor_updates = merge_ancestry.flatten_updates(
                survivor_row,
                flatten_donors,
                ancestor_rows,
                user_managed=_policy_user_managed,
                chain_repair=smart_merge_flatten_chain_repair_enabled(),
            )
            if reason is not None:
                raise _flatten_rejected(reason)
            ancestors = set(union)
        else:
            ancestors = {cid for row in records for cid in row.get('sync_merged_from', [])}
            ancestors.update(cid for cid in matched if cid != canonical)
        result['sync_merged_from'] = sorted(ancestors)
        if result['sync_live_target']:
            result.pop(bridge_pending.FIELD, None)
        elif (
            not is_user_curated(result)
            and not merge_before_processing.already_processed(result)
            and result.get('status') == 'completed'
            and live_overlap_enabled()
        ):
            # A coarse live hint is enough to hold visibility, never enough to
            # transfer speech. The bridge revalidates recorded overlap later.
            pending_targets = [
                raw
                for cid in live_candidate_ids
                if (raw := load(cid))
                and not tombstoned(cid)
                and not recording_denied(raw)
                and raw.get('status') in ('in_progress', 'processing')
                and capture_mismatch(raw, incoming, user_ref.id) == 'none'
                and discoverable_live_overlap(raw, incoming)
            ]
            if pending_targets and bridge_pending.FIELD not in result:
                pending_target = min(pending_targets, key=lambda raw: raw['id'])
                result[bridge_pending.FIELD] = {
                    'target_id': pending_target['id'],
                    'expires_at': time.time() + bridge_pending.MAX_WAIT_SECONDS,
                }
        if incoming.get('geolocation') and not result.get('geolocation'):
            result['geolocation'] = incoming['geolocation']

        # Read all occupied day buckets before the first write.
        index.read(extent)
        result.update(write_span(result, arrival_at=incoming.get('arrival_at')))
        if survivors or transfers:
            rearm_on_revision_change(current or {}, result)
            quiet_server.announce_new_words(result)
            if result.get('recording'):
                # v3: the landing time commits with the speech it describes.
                result[SPEECH_LANDED_FIELD] = datetime.now(timezone.utc)
                quiet_server.stamp_released_words(result, records, held_accepted_at)
        donor_updates = {cid: _donor_redirect_patch(raw, canonical) for cid, raw in matched.items() if cid != canonical}
        custody_donors = {
            row['id']: row
            for row in records
            if row['id'] in donor_updates and (row.get('claims') or recording_cuts.shows_deletion(row))
        }
        custody_updates = {}
        if custody_donors:
            try:
                if any(recording_cuts.shows_deletion(row) for row in custody_donors.values()):
                    raise sync_custody.CustodyBlocked('deletion_custody')
                custody_updates = sync_custody.transfer(result, custody_donors, custody_card)
                if any(
                    projected_document_bytes(collection.document(cid), patch, load(cid))
                    > CONVERSATION_ABSORPTION_BYTE_CAP
                    for cid, patch in custody_updates.items()
                    if cid not in donor_updates and cid != canonical
                ):
                    raise sync_custody.CustodyBlocked('card_size_budget')
            except sync_custody.CustodyBlocked as error:
                logger.info('event=sync_v3_custody outcome=kept_source reason=%s', error)
                if own_id in custody_donors and plan_target_id:
                    raise SyncAssignmentConflict('explicit redirect would strand v3 custody', subtype=Reason.V3_CUSTODY)
                own_custody_anchor = custody_anchor or (own_id if own_id in custody_donors else None)
                return plan(
                    excluded | (custody_donors.keys() - {own_custody_anchor}),
                    segment_indices,
                    isolated_id=isolated_id,
                    speech_interval=speech_interval,
                    custody_anchor=own_custody_anchor,
                )
            if custody_updates:
                result['claims'] = custody_updates.pop(canonical)['claims']
                result['v3_pending'] = True
                result['v3_pending_since'] = result.get('v3_pending_since') or datetime.now(timezone.utc)
                for cid in custody_donors:
                    donor_updates[cid].update(custody_updates.pop(cid))
        # Only words the row did not already hold count: a safety-copy re-transcription of speech the
        # live socket delivered before the End is not a late tail.
        tail_patch = late_tail_patch(
            current or {},
            [seg['timestamp'] for seg in survivors],
            result['sync_content_revision'],
            texts=[seg.get('text') for seg in survivors],
            existing_texts=[seg.get('text') for seg in existing],
        )
        if tail_patch:
            result.update(end_tail_revision=tail_patch['end_tail_revision'], end_tail_pending=False)
        payload = encode(result)
        payload.pop('photos', None)
        if current is not None:
            omit_unchanged_conversation_authority(payload, current)
        estimated_bytes = _stored_document_bytes(collection.document(canonical), payload, current, invalidate)
        absorption_bytes = max(
            [estimated_bytes]
            + [
                projected_document_bytes(collection.document(cid), patch, load(cid))
                for cid, patch in {**donor_updates, **ancestor_updates}.items()
            ]
        )
        if append_stats is not None:
            append_stats['span_delta_bucket'] = _lineage_span_delta_bucket(
                stamp_fallback_live, plan_target_id, current, result
            )
        return _Plan(
            canonical,
            matched,
            result,
            created,
            survivors,
            kept,
            donor_updates,
            absorption_bytes,
            payload,
            ancestor_updates,
            _stored_document_bytes(collection.document(canonical), payload, current, invalidate),
            bridge,
            append_stats,
            custody_updates,
        )

    # Every plan is read-only, so a full canonical can be dropped and the
    # assignment re-planned inside the same transaction before any write. The
    # decision is made only from the complete encoded plan against the budget,
    # so a write that fits behaves exactly as before. Each accepted rollover is
    # itself re-checked (a chain of full rows costs one plan per row, which only
    # an account at the ceiling pays). The loop terminates: a plan never
    # matches or targets an excluded row, so every pass excludes at least one
    # new conversation from the finite set this transaction can read.
    excluded: frozenset[str] = frozenset()
    segment_indices = tuple(range(len(incoming['transcript_segments'])))

    def isolated_privacy_plan(indices: tuple[int, ...]) -> _Plan:
        nonlocal live_stats, excluded
        isolated_id = str(uuid5(NAMESPACE_URL, f'sync-privacy-replan:{incoming["id"]}'))
        live_stats = None
        excluded = frozenset(read) - {isolated_id}
        result = plan(excluded, indices, isolated_id=isolated_id)
        logger.info('event=sync_assignment_target outcome=privacy_isolated created=%s', str(result.created).lower())
        return result

    own_ids = frozenset(cid for cid in (own_id, incoming['id']) if cid)

    def recording_refusal(error: BatchPrivacyBlocked) -> bool:
        # Only the fenced projector opts in; every other caller keeps failing closed.
        return bool(
            exclude_recording_denied
            and error.reason == BatchPrivacyReason.RECORDING_PRIVACY_CHANGED
            and error.conversation_id
        )

    def replannable_privacy_refusal(error: BatchPrivacyBlocked) -> bool:
        if error.reason == BatchPrivacyReason.CONVERSATION_DELETED:
            return bool(error.conversation_id)
        # A recording refusal on an explicit caller target or this input's own
        # retry anchor fails closed. Only candidate, donor, or ancestor refusals
        # (including a plain own anchor carrying a denied ancestor) replan.
        return recording_refusal(error) and error.conversation_id not in (explicit_target_ids | own_ids)

    def privacy_plan(seed: frozenset[str], indices: tuple[int, ...]) -> _Plan:
        """Plan once, then at most one read-only replan before isolating this input.

        Bounded: two plans and one isolated plan at most. A replanned plan never
        writes over a stored row (a redirect tombstone included) as a new row.
        """
        nonlocal excluded, privacy_excluded, privacy_excluded_reason
        try:
            return plan(seed, indices)
        except BatchPrivacyBlocked as error:
            if error.reason in STRUCTURAL_REASONS:
                # An unrelated donor graph/budget must not withhold this live
                # input. The isolated plan reruns every source and target fence.
                return isolated_privacy_plan(indices)
            if not replannable_privacy_refusal(error):
                raise
            # Validation can also discover deleted or recording-policy-denied
            # ancestry on an otherwise live donor. One read-only re-plan excludes
            # every row carrying that source.
            denied = error.conversation_id
            assert denied is not None
            privacy_excluded_reason = error.reason.value
            carriers = {cid for cid, row in read.items() if row and denied in (row.get('sync_merged_from') or [])}
            excluded = privacy_excluded = frozenset(seed | {denied} | carriers)
            logger.info('event=sync_assignment_target outcome=privacy_replan excluded=%d', len(excluded))
            record_fallback(
                component='sync_dispatch',
                from_mode='canonical_append',
                to_mode='privacy_replan',
                reason='policy',
                outcome='degraded',
                log=logger,
            )
            if recording_refusal(error):
                if discovered_target and target_id in privacy_excluded:
                    # The discovered target (or its ancestry) is denied: reassign without it.
                    raise SyncDiscoveredTargetDenied() from error
                if own_ids & privacy_excluded:
                    # The retry anchor (or the row it redirects into) is unwritable.
                    # Keep this input in its own row; the anchor and its tombstone
                    # stay untouched.
                    return isolated_privacy_plan(indices)
            try:
                chosen = plan(excluded, indices)
            except BatchPrivacyBlocked as second_error:
                if not replannable_privacy_refusal(second_error) and second_error.reason not in STRUCTURAL_REASONS:
                    raise
                return isolated_privacy_plan(indices)
            if chosen.created and read.get(chosen.canonical) is not None:
                # The replan fell back to a stored row it no longer matches (for
                # example the input's own redirect tombstone). Never overwrite it.
                return isolated_privacy_plan(indices)
            return chosen

    chosen = replacement or privacy_plan(excluded, segment_indices)
    stamp_gap_refused = False
    if (
        lineage_binding == 'stamp_fallback'
        and target_id
        and target is not None
        and chosen.result.get('sync_live_target')
        and _lineage_span_delta_bucket(True, target_id, chosen.matched.get(target_id), chosen.result) == 'gt_300'
    ):
        # A literal fallback stamp carries no interval proof. Do not widen a
        # live extent across this gap. Re-run the ordinary unstamped rules,
        # keeping only new speech; landed text and retry/deletion fences stay
        # with their existing owners. Proven interval targets never enter here.
        if not chosen.kept:
            # The widened plan may contain landed donors even though all new
            # lines were deduped. An empty temporal replan can still absorb or
            # rebase those rows. Acknowledge against the existing retry owner
            # (otherwise the live target), without committing any of the plan.
            no_op = decode(own_anchor if own_anchor is not None else target)
            no_op['id'] = own_id if own_anchor is not None else target_id
            no_op.setdefault('sync_relevance', 'keep')
            if no_op['id'] == target_id:
                no_op['sync_live_target'] = True
            no_op['_sync_lineage_repeat_only'] = True
            no_op['_sync_lineage_stamp_gap_refused'] = True
            if no_op['id'] == target_id and chosen.append_stats is not None:
                no_op['_sync_lineage_dedupe'] = dict(
                    chosen.append_stats,
                    appended_seconds=0.0,
                    appended_seconds_overlapping_live=0.0,
                    repeat_only=True,
                    span_delta_bucket='0',
                )
            if no_op['id'] == target_id and live_stats is not None and live_stats['sync_retry']:
                no_op['_sync_lineage_completion_pending'] = True
            no_op['_sync_projected_size_bucket'] = projected_size_bucket(
                projected_document_bytes(
                    collection.document(no_op['id']), {}, own_anchor if own_anchor is not None else target
                )
            )
            return no_op, False, []
        if discover_on_reroute:
            # No writes have happened. The adapter discovers outside this
            # transaction, then retries the target, deletion and lease fences
            # along with every candidate read before committing the reroute.
            raise SyncAssignmentDiscoveryRequired()
        refused_id = target_id
        target_id, target, target_hint = None, None, None
        live_stats = None
        stamp_fallback_live = False
        excluded = privacy_excluded | {refused_id}
        # Reroute discovery is observation-only. Read every hint before writes
        # for contention and gate-3 classification, without adopting a live row.
        for cid in live_candidate_ids:
            load(cid)
        segment_indices = chosen.kept
        # Keep rows a privacy replan already excluded, and handle a refusal the
        # reroute meets the same bounded way as the first plan.
        chosen = privacy_plan(excluded, segment_indices)
        stamp_gap_refused = True
    if (
        live_stats is not None
        and not chosen.survivors
        and not chosen.created
        and chosen.canonical == target_id
        and target is not None
        and not chosen.donor_updates
    ):
        # Every incoming segment repeated speech already on the explicit live
        # target. Acknowledge without any writes; a sync-scoped retry still
        # completes the enrichment the earlier commit owed. A requested
        # donor absorption is the exception: the donor redirect and cumulative
        # ancestry are writes this call owes even when all its words repeat.
        no_op = decode(chosen.matched[chosen.canonical])
        no_op['id'] = chosen.canonical
        no_op['sync_live_target'] = chosen.result['sync_live_target']
        no_op.setdefault('sync_relevance', 'keep')
        no_op['_sync_lineage_repeat_only'] = True
        if live_stats['sync_retry']:
            no_op['_sync_lineage_completion_pending'] = True
        no_op['_sync_lineage_dedupe'] = {
            'appended_seconds': 0.0,
            'appended_seconds_overlapping_live': 0.0,
            'dropped_as_repeat_seconds': bounded_span_seconds(incoming['transcript_segments']),
            'alignment_method': append_alignment_method(live_stats['report'], live_stats['exact_retries']),
            'repeat_only': True,
            'lineage_admitted': bool(chosen.append_stats and chosen.append_stats['lineage_admitted']),
            'span_delta_bucket': _lineage_span_delta_bucket(
                stamp_fallback_live, target_id, chosen.matched.get(chosen.canonical), no_op
            ),
        }
        if chosen.append_stats and 'late_upload' in chosen.append_stats:
            no_op['_sync_lineage_dedupe']['late_upload'] = chosen.append_stats['late_upload']
        if stamp_fallback_live:
            no_op['_sync_lineage_stamp_append'] = no_op['_sync_lineage_dedupe']['span_delta_bucket']
        no_op['_sync_projected_size_bucket'] = projected_size_bucket(
            projected_document_bytes(collection.document(chosen.canonical), {}, chosen.matched[chosen.canonical])
        )
        return no_op, False, []

    def available(candidate: _Plan, denied: frozenset[str]) -> bool:
        # A plan that lost its last bridge can fall back to incoming['id'].
        # That is not a create when the ID already owns durable speech.
        return candidate.canonical not in denied and not (
            candidate.created and (read.get(candidate.canonical) is not None or not candidate.survivors)
        )

    extra_plans: list[_Plan] = []
    rollover_state = _SizeRollover()

    def fresh_size_plans(indices: tuple[int, ...]) -> _Plan:
        """Read/encode every ordered part before any write; never inherit old speech.

        Stable IDs make an interrupted reply replayable. A commit-proven full
        part gets another deterministic slot, without overwriting its contents.
        """
        nonlocal live_stats
        live_stats = None

        def split(part: tuple[int, ...]) -> list[_Plan]:
            slot = 0
            while True:
                cid = str(uuid5(NAMESPACE_URL, f'sync-size-rollover:{incoming["id"]}:{part[0] if part else 0}:{slot}'))
                if cid not in full_ids:
                    break
                slot += 1
            candidate = plan(frozenset(read) - {cid}, part, isolated_id=cid, speech_interval=True)
            if candidate.estimated_bytes <= SYNC_CONVERSATION_BYTE_BUDGET:
                return [candidate]
            if len(part) <= 1:
                logger.warning(
                    'event=sync_assignment_target reason=size_rollover_unavailable outcome=rejected '
                    'trigger=%s projected_size_bucket=%s %s',
                    rollover_state.trigger,
                    projected_size_bucket(candidate.estimated_bytes),
                    size_fields(candidate.result),
                )
                raise SyncAssignmentConflict(
                    'incoming segment exceeds sync size budget', subtype=Reason.SIZE_CAP_ROLLOVER_UNAVAILABLE
                )
            middle = len(part) // 2
            return split(part[:middle]) + split(part[middle:])

        parts = split(indices)
        extra_plans[:] = parts[1:]
        return parts[0]

    def stop_absorption(chosen: _Plan) -> _Plan:
        nonlocal excluded, live_stats
        # Remove the last donor and re-run discovery without its bridge.
        # Reconsider input deduped against that donor: it no longer belongs
        # to the survivor. No donor/ancestor patch has been staged.
        logger.warning(
            'event=sync_assignment_target outcome=size_cap_stop projected_size_bucket=%s',
            projected_size_bucket(chosen.absorption_bytes),
        )
        rollover_state.trigger = rollover_state.trigger or 'size_cap'
        if rollover_state.payload is None:
            rollover_state.payload = chosen.result
        record_fallback(
            component='sync_dispatch',
            from_mode='canonical_append',
            to_mode='size_rollover',
            reason='policy',
            outcome='degraded',
            log=logger,
        )
        for drop in ({max(chosen.donor_updates)}, {chosen.canonical}):
            denied = excluded | drop
            live_stats = None
            try:
                candidate = plan(denied, segment_indices)
            except (SyncAssignmentSuperseded, SyncAssignmentConflict):
                continue
            if available(candidate, denied):
                # If removing a donor strands its own incoming anchor, leave
                # the old survivor alone and append/dedupe at that donor.
                excluded = denied
                return candidate
        excluded |= set(chosen.matched) | {chosen.canonical}
        return fresh_size_plans(segment_indices)

    while True:
        drop = (set(chosen.matched) | {chosen.canonical}) & full_ids
        if (chosen.grows or replacement is chosen) and chosen.estimated_bytes > SYNC_CONVERSATION_BYTE_BUDGET:
            drop.add(chosen.canonical)
        over_absorption_cap = bool(chosen.donor_updates and chosen.absorption_bytes > CONVERSATION_ABSORPTION_BYTE_CAP)
        if not drop and over_absorption_cap:
            chosen = stop_absorption(chosen)
            continue
        if not drop:
            if chosen.estimated_bytes > SYNC_CONVERSATION_BYTE_BUDGET and not chosen.grows:
                # Every word is already durable. Acknowledge it without even
                # staging a metadata-only update to an oversized document.
                no_op = decode(chosen.matched[chosen.canonical])
                no_op['sync_live_target'] = chosen.result['sync_live_target']
                no_op.setdefault('sync_relevance', 'keep')
                no_op['_sync_projected_size_bucket'] = projected_size_bucket(chosen.estimated_bytes)
                return no_op, False, []
            break
        rollover_state.trigger = rollover_state.trigger or ('commit_limit' if drop & full_ids else 'estimate')
        if rollover_state.payload is None:
            rollover_state.payload = chosen.result
            rollover_state.cid = next(iter(sorted(drop & full_ids)), None)
        try:
            # Only speech the full plan found new moves on, so text already in
            # the full conversation is not duplicated into the rollover.
            rollover: _Plan | None = plan(excluded | drop, chosen.kept)
        except (SyncAssignmentSuperseded, SyncAssignmentConflict):
            rollover = None
        if rollover is None or not available(rollover, excluded | drop):
            if over_absorption_cap:
                # Stop donor absorption before choosing an alternate home.
                chosen = stop_absorption(chosen)
                continue
            excluded |= drop
            chosen = fresh_size_plans(chosen.kept)
            break
        segment_indices = chosen.kept
        excluded, chosen = excluded | drop, rollover
    if (
        rollover_state.trigger is not None
        and excluded
        and (rollover_state.trigger != 'size_cap' or chosen.canonical != (rollover_state.payload or {}).get('id'))
    ):
        # One event per committed plan, however many full rows it stepped past.
        log_size_rollover(
            logger,
            'event=sync_assignment_target reason=size_rollover outcome=rolled_over '
            'trigger=%s created=%s excluded=%d projected_size_bucket=%s %s',
            rollover_state.trigger,
            str(chosen.created).lower(),
            len(excluded),
            projected_size_bucket(chosen.estimated_bytes),
            size_fields(
                rollover_state.payload,
                cid=rollover_state.cid,
                target_kind='new_row' if chosen.created else 'sibling_row',
            ),
        )
        record_fallback(
            component='sync_dispatch',
            from_mode='canonical_append',
            to_mode='size_rollover',
            reason='policy',
            outcome='degraded',
            log=logger,
        )

    canonical, matched, result = chosen.canonical, chosen.matched, chosen.result
    created, survivors = chosen.created, chosen.survivors
    plans = [chosen, *extra_plans]
    if redrive_target and any(
        (row := accepted.matched.get(accepted.canonical) or {}).get('discarded')
        and (record_span is None or not is_automatic_discard(row))
        for accepted in plans
    ):
        raise SyncAssignmentConflict('record target discarded', subtype=Reason.RECORD_TARGET_DISCARDED)
    for accepted in plans:
        lineage_updates = set(accepted.donor_updates) | set(accepted.ancestor_updates)
        if lineage_updates and any(has_retained_custody(load(cid)) for cid in {*lineage_updates, accepted.canonical}):
            raise SyncAssignmentConflict(
                'retained WAL lineage requires merge authority', subtype=Reason.ANCESTRY_FLATTEN_REJECTED
            )
    remember_size_payload(canonical, result)
    for accepted in plans:
        remember_size_payload(accepted.canonical, accepted.result)
        payload = accepted.payload
        before = accepted.matched.get(accepted.canonical)
        stage_conversation_flow(transaction, before or {}, payload)
        if skip_search_index_ids is not None and _is_provably_raw_recording(accepted.result):
            fresh = accepted.created is True and before is None and read.get(accepted.canonical) is None
            if fresh or (accepted.created is False and _is_provably_raw_recording(before)):
                skip_search_index_ids.append(accepted.canonical)
        if accepted.created:
            # DELETE_FIELD is invalid in a Firestore set without merge.
            clears: dict = {}
            invalidate(clears)
            for field in clears:
                payload.pop(field, None)
            transaction.set(collection.document(accepted.canonical), payload)
        else:
            invalidate(payload)
            transaction.update(collection.document(accepted.canonical), payload)
        for cid, patch in accepted.donor_updates.items():
            transaction.update(collection.document(cid), patch)
        for ancestor_id, patch in accepted.ancestor_updates.items():
            transaction.update(collection.document(ancestor_id), patch)
        for cid, patch in (accepted.custody_updates or {}).items():
            transaction.update(collection.document(cid), patch)
        index.write(accepted.result, set(accepted.matched) | {accepted.canonical})
        if accepted.created:
            # The encoder can add a first-week stamp. Return the committed
            # scheduling fields to the producer alongside the logical row.
            for field in ('finished_at', 'created_at', 'started_at', 'first_week_summary', 'processing_tier'):
                if field in payload:
                    accepted.result[field] = deepcopy(payload[field])
                else:
                    accepted.result.pop(field, None)
    if extra_plans:
        result['_sync_size_rollover_rows'] = [(p.result, p.created) for p in extra_plans]
        survivors = [s for p in plans for s in p.survivors]
    if absorbed is not None:
        absorbed[:] = sorted(cid for cid in matched if cid != canonical)
    if chosen.bridge is not None:
        result['_sync_lineage_bridge'] = chosen.bridge
    if created and lineage_eligible and sync_lineage_resolve_enabled():
        # Only the final successful transaction's observation is emitted after commit.
        candidates_read = all(cid in read for cid in live_candidate_ids)
        result['_sync_lineage_created'] = created_sync_row_observation(
            [row for row in read.values() if row is not None],
            result,
            incoming,
            lookup_complete=live_lookup_complete and candidates_read,
            lookup_incomplete_reason=live_lookup_incomplete_reason,
            candidates_read=candidates_read,
        )
    if chosen.append_stats is not None:
        result['_sync_lineage_dedupe'] = chosen.append_stats
    if stamp_fallback_live and canonical == target_id and not created and result.get('sync_live_target'):
        result['_sync_lineage_stamp_append'] = _lineage_span_delta_bucket(
            True, target_id, matched.get(canonical), result
        )
    if stamp_gap_refused:
        result['_sync_lineage_stamp_gap_refused'] = True
    if temporal_live:
        logger.info('event=sync_live_overlap outcome=%s', 'merged' if canonical == target_id else 'published')
    result['_sync_projected_size_bucket'] = projected_size_bucket(chosen.estimated_bytes)
    capture_assignment_metrics(result, plans)
    return result, created, survivors


def _donor_redirect_patch(row: dict, canonical: str) -> dict:
    # Hidden redirect, retained for late uploads and owner detail reads; never
    # confuse it with a user discard that can be restored independently.
    return {
        'deleted': True,
        'discarded': True,
        'summary_due_at': None,
        'sync_merged_into': canonical,
        **(
            {
                'relevance_decision': {
                    'verdict': 'absorbed',
                    'decided_by': 'policy',
                    'reason': 'sync_merge',
                    'neighbor_id': canonical,
                    'trigger': 'sync_intake',
                }
            }
            if occasion_relevance_enabled()
            else {}
        ),
        'sync_content_revision': (row.get('sync_content_revision') or 0) + 1,
    }


def _stored_document_bytes(
    reference: Any, payload: dict, current: dict | None, invalidate: Callable[[dict], None]
) -> int:
    """Estimated size of the canonical document after this write commits.

    A create stores the payload; an update replaces the named top-level fields
    of the stored (encoded) row and removes the invalidated projection fields.
    """
    stored = dict(current or {})
    patch = dict(payload)
    clears: dict = {}
    invalidate(clears)
    for field in clears:
        stored.pop(field, None)
        patch.pop(field, None)
    return projected_document_bytes(reference, patch, stored)


def size_limited_conversation(error: BaseException, canonical: Optional[str]) -> tuple[Optional[str], str]:
    """``(conversation id that cannot grow, bounded doc kind)`` for a size-limit commit rejection.

    Only a conversation can be routed around: the one the message names (the
    canonical, or a donor whose redirect write was rejected), or the attempted
    canonical when the message names no document. An index document yields no
    id, so that failure stands. The kind is stamped on the error for the
    pipeline's ``sync_persistence_exception`` line; ids and paths are never logged.
    """
    if not is_document_size_limit_error(error):
        return None, 'none'
    kind = firestore_document_kind(error)
    path = firestore_error_document_path(error)
    named: Optional[str] = None
    if kind == 'conversation' and path:
        named = path[-1]
        if named != canonical:
            kind = 'donor'
    elif kind == 'none' and '/documents/' not in str(error):
        # Only a message that names no document at all is attributed to the
        # canonical; an unparseable path could be an index document.
        named = canonical
    setattr(error, 'sync_firestore_doc_kind', kind)
    return named, kind


def run_with_size_limit_backstop(
    run: Callable[[frozenset[str]], _T], attempted_canonical: Callable[[], Optional[str]]
) -> _T:
    """Run the assignment transaction; after a size-limit rejection, retry exactly once.

    ``run(full_ids)`` runs one complete transaction. The retry marks the
    rejected conversation full, so ``assign_in_transaction`` re-plans without
    it and re-runs every fence; an identical later retry finds the rollover row
    by interval and deduplicates. A second rejection is raised unchanged and
    counts as a strike exactly as before.
    """
    with size_backstop_scope():
        return _run_size_backstop(run, attempted_canonical)


def _run_size_backstop(run: Callable[[frozenset[str]], _T], attempted_canonical: Callable[[], Optional[str]]) -> _T:
    try:
        result = run(frozenset())
        finish_size_attempt(logger, committed=True)
        return result
    except Exception as error:
        finish_size_attempt(logger, committed=False)
        full_id, kind = size_limited_conversation(error, attempted_canonical())
        if is_document_size_limit_error(error):
            setattr(error, 'sync_size_fields', size_fields(cid=full_id))
        if full_id is None:
            raise
    logger.warning(
        'event=sync_assignment_target reason=size_limit_retry outcome=rejected firestore_doc_kind=%s %s',
        kind,
        size_fields(cid=full_id),
    )
    record_fallback(
        component='sync_dispatch',
        from_mode='canonical_append',
        to_mode='size_limit_retry',
        reason='other',
        outcome='degraded',
        log=logger,
    )
    try:
        result = run(frozenset({full_id}))
        finish_size_attempt(logger, committed=True)
        return result
    except Exception as error:
        finish_size_attempt(logger, committed=False)
        full_id, _ = size_limited_conversation(error, attempted_canonical())
        if is_document_size_limit_error(error):
            setattr(error, 'sync_size_fields', size_fields(cid=full_id))
        raise
