"""Transactional replacement of a finalized provisional record, preserving annotations."""

from copy import deepcopy
from datetime import datetime, timezone

import math

from config.refactor_modes import record_upload_words_enabled
from config.record_audio import restore_pending
from config.server_batch import manual_end_marker_enabled
from utils.conversations.v3.policy import NATIVE_MANUAL_STOP
from utils.batch_pipeline import empty_transcription
from utils.batch_pipeline.record_upload_lines import LANDED, landed_units, uncovered
from utils.conversations.final_pass_remap import remap_final_record
from utils.conversations.fragment_visibility import is_automatic_discard
from utils.conversations.summary_delivery import stamp_projection_debt
from utils.conversations.v3.live import FINISH_RECORDING_FIELD
from utils.manual_speaker_assignments import (
    apply_manual_assignments,
    manual_assignment_decision,
    manual_rejected_speakers,
)
from utils.observability.fallback import record_fallback
from utils.stt.speaker_identity import ConversationSpeakerIdAllocator
from utils.sync.assignment_errors import SyncAssignmentConflict
from utils.sync.assignment_errors import SyncAssignmentConflictReason as Reason

# What a landing leaves on a recording besides text.
LANDING_RECEIPT = ('record_projection_revision', LANDED, empty_transcription.FIELD)


def replace_record(
    current: dict, incoming: dict, span: dict, *, obligations: tuple[dict, ...] = ()
) -> tuple[dict, list[dict]]:
    if current.get('record_lane_owner') not in {'batch_live_v1', 'batch_sync_v1'}:
        raise SyncAssignmentConflict('record route owner changed', subtype=Reason.RECORD_ROUTE_OWNER_CHANGED)
    if current.get('deleted'):
        raise SyncAssignmentConflict('record target retired', subtype=Reason.RECORD_TARGET_RETIRED)
    if current.get('discarded') and not is_automatic_discard(current):
        # Recoverable: the user can restore a discarded record without a status change.
        raise SyncAssignmentConflict('record target discarded', subtype=Reason.RECORD_TARGET_DISCARDED)
    if current.get('status') != 'completed':
        raise SyncAssignmentConflict('record finalize still pending', subtype=Reason.RECORD_FINALIZE_PENDING)
    if current.get('uses_custom_stt') or current.get('data_protection_level', 'enhanced') not in {
        'standard',
        'enhanced',
    }:
        raise SyncAssignmentConflict('record privacy changed', subtype=Reason.RECORD_PRIVACY_CHANGED)
    result = deepcopy(current)
    origin = current['started_at'].timestamp()
    start, end = span['start'] - origin, span['end'] - origin
    old = current.get('transcript_segments') or []
    # Every partial pass fills empty spans, including the initial generation.
    covered = [] if span.get('preserve_existing') else [s for s in old if start <= (s['start'] + s['end']) / 2 < end]
    new = deepcopy(incoming['transcript_segments'])
    shift = incoming['started_at'].timestamp() - origin
    allocator = ConversationSpeakerIdAllocator()
    allocator.hydrate(old)
    placed = []
    for segment in new:
        if span.get('preserve_existing') and not _placed(segment):
            continue
        segment['start'] += shift
        segment['end'] += shift
        if span.get('preserve_existing'):
            # A partial result may only fill demonstrably empty time. Never
            # split an ASR sentence across existing text or guess its alignment.
            if not _placed(segment) or any(
                not _placed(existing) or segment['start'] < existing['end'] and existing['start'] < segment['end']
                for existing in old
            ):
                continue
        if segment['start'] < 0:
            segment['audio_alignment'], segment['audio_capture_run'] = 'unplaced', None
        allocator.assign(segment)
        placed.append(segment)
    new = placed
    receipt = current.get('manual_speaker_assignments') or {}
    # IDs can be referenced by summaries, corrections and translation caches.
    # Preserve those anchors and the user's text verbatim; fail closed when a
    # stored sentence straddles incompatible new voices. Unannotated provisional
    # rows are replaced by the record transcript, including new ASR words.
    protected = bool(
        receipt
        or current.get('has_transcript_corrections')
        or current.get('translation_materializations')
        or current.get('apps_results')
        or current.get('note_claims')
        or _has_refs(current.get('structured'))
        or any(s.get('translations') or s.get('speaker_label_source') in {'manual', 'carried'} for s in covered)
    )
    landed = landed_units(current)
    # After a person deleted a conversation, a phone line can bring that speech back on another clock, so none is kept.
    kept = []
    if covered and record_upload_words_enabled() and not current.get('deleted_spans'):
        kept = uncovered(covered, new, landed)
    left_alone = {id(s) for s in kept}
    replaced = [s for s in covered if id(s) not in left_alone]
    if protected and kept and not replaced:
        # A protected pass only promotes speakers on stored text: no raw ASR beside a user's edits.
        new = []
    if protected and replaced:
        try:
            patch = remap_final_record(
                replaced, new, receipt, current.get('structured') or {}, clock_offset=0, protect_legacy_owner=False
            )
        except ValueError:
            record_fallback(
                component='stt_selection', from_mode='none', to_mode='none', reason='other', outcome='degraded'
            )
            # The original text/translation cannot safely be split. Its ID and
            # all annotations survive; do not impute one of several new voices.
            scope = new[0].get('speaker_id_scope') if new else f"final:batch:silence:{incoming['id']}"
            receipt = deepcopy(receipt)
            decisions = receipt.setdefault('segments', {})
            rejected = manual_rejected_speakers(receipt)
            for original in replaced:
                decision = manual_assignment_decision(original, receipt, rejected)
                if decision is not None:
                    decisions[original['id']] = decision
            new = deepcopy(replaced)
            for segment in new:
                original = dict(segment)
                segment.update(
                    speaker=f"BATCH_UNASSIGNED_{segment['id']}",
                    speaker_id=-1,
                    speaker_id_scope=scope,
                    is_user=False,
                    person_id=None,
                    speaker_identity_status='ambiguous',
                    speaker_match_source='batch_abstention',
                )
                if original.get('speaker_label_source') in {'manual', 'carried'}:
                    segment.update(
                        is_user=original.get('is_user', False),
                        person_id=original.get('person_id'),
                        speaker_label_source=original['speaker_label_source'],
                    )
                allocator.assign(segment)
            new = apply_manual_assignments(new, receipt)
        else:
            new = patch['transcript_segments']
            # Preserve receipts for untouched capture units too.
            updated = deepcopy(receipt)
            updated.setdefault('segments', {}).update(patch['manual_speaker_assignments'].get('segments') or {})
            receipt = updated
    retained = [s for s in old if s not in covered]
    if protected:
        # The pass returns every stored line it decided on, changed or not.
        new = [*new, *deepcopy(kept)]
    else:
        retained += [_unplaced(s, allocator) for s in kept]
    segments = retained + new
    segments.sort(key=lambda s: (s['start'], s['end'], s['id']))
    result.update(
        transcript_segments=apply_manual_assignments(segments, receipt),
        manual_speaker_assignments=receipt,
        sync_content_revision=int(current.get('sync_content_revision') or 0) + 1,
        record_projection_revision=int(current.get('record_projection_revision') or 0) + 1,
        has_content=bool(segments),
        sync_live_target=True,
    )
    if landed is not None:
        landed |= {s['speaker_id_scope'] for s in incoming['transcript_segments'] if s.get('speaker_id_scope')}
        result[LANDED] = {'revision': result['record_projection_revision'], 'scopes': sorted(landed)}
    # A no-pointer Finish can arrive after the admission worker read its snapshot.
    # The single-unit transcript commit can honor a window-targeted request.
    # Recording-only requests wait for the native whole-record ledger commit.
    if (
        new
        and span.get('whole_native_record')
        and current.get('recording')
        and current.get('v3_manual_end_requested')
        and not current.get(NATIVE_MANUAL_STOP)
        and not current.get(FINISH_RECORDING_FIELD)
        and not current.get('v3_manual_end')
        and manual_end_marker_enabled()
    ):
        result.update(
            v3_manual_end=True,
            v3_pending=True,
            v3_pending_since=current.get('v3_pending_since') or datetime.now(timezone.utc),
        )
    empty_transcription.stamp(current, result, span)
    if new and is_automatic_discard(current) and not restore_pending(current, *obligations):
        # Later speech supersedes an ordinary automatic verdict. A pending
        # explicit restore keeps its discard until the metadata commit wins.
        result['discarded'] = False
        result['relevance_decision'] = None
    finish = incoming.get('finished_at')
    if finish is not None and (result.get('finished_at') is None or finish > result['finished_at']):
        result['finished_at'] = finish
    if new:
        # A batch row that completes with no title never passes through the
        # server-minimum intake path, so the projection is the only write that
        # can stamp the first-summary debt Home and the repair read.
        stamp_projection_debt(result)
    return result, new


def _unplaced(line, allocator):
    """A kept line without a named speaker shows no numbered voice beside the final transcript's own."""
    if line.get('is_user') or line.get('person_id') or line.get('speaker_label_source') in {'manual', 'carried'}:
        return line
    line = dict(line)
    line.update(
        speaker=f"BATCH_UNASSIGNED_{line['id']}",
        speaker_id=-1,
        speaker_identity_status='ambiguous',
        speaker_match_source='batch_abstention',
    )
    allocator.assign(line)
    return line


def _placed(segment):
    start, end = segment.get('start'), segment.get('end')
    return (
        type(start) in {int, float}
        and type(end) in {int, float}
        and math.isfinite(start)
        and math.isfinite(end)
        and 0 <= start < end
        and segment.get('audio_alignment') in {None, 'placed'}
    )


def _has_refs(value):
    if isinstance(value, dict):
        return any((key == 'source_segment_ids' and bool(child)) or _has_refs(child) for key, child in value.items())
    if isinstance(value, list):
        return any(_has_refs(child) for child in value)
    return False
