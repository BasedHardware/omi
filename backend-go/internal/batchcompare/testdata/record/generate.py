"""Regenerate with backend/.venv/bin/python from the product checkout.

Record-replacement replay-oracle cases. Each part runs Python's serving
builder and the real assignment body (`assignment.py:379-405` ->
`live_projection.replace_record`) against the strict in-memory transaction
of the assignment goldens. The cases carry the replacement span exactly as
serving derives it from the frozen binding (`projection.py:1176-1183`), and
the restore obligation reread (`conversations.py:6208-6212`). Payloads are
decoded (before storage protection); the Go adapter owns encoding.
"""

from copy import deepcopy
from datetime import datetime, timezone
from importlib import util
from pathlib import Path
from unittest.mock import patch
import json
import os
import socket

HERE = Path(__file__).resolve().parent
_spec = util.spec_from_file_location(
    'assign_golden', HERE.parents[2] / 'batch' / 'rules' / 'testdata' / 'assign' / 'generate.py'
)
golden = util.module_from_spec(_spec)
_spec.loader.exec_module(golden)

from config.policy import ProjectionPolicy  # noqa: E402  (path set by the shared generator)
from utils.batch_pipeline import live_projection, projection, projection_parts  # noqa: E402
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem  # noqa: E402
from utils.conversations import summary_delivery  # noqa: E402
from utils.conversations.recorded_time import write_span  # noqa: E402
from utils.conversations.v3 import triggers  # noqa: E402
from utils.sync import assignment  # noqa: E402

AT, NOW, OWNER = golden.AT, golden.NOW, golden.OWNER
TARGET = 'record'


def replacement_span(item, binding, outcome=None):
    """projection.py:1176-1183 for speech, :997-1005 for a terminal-empty unit."""
    span = {'start': item.capture_at, 'end': item.capture_at + item.duration_seconds}
    if outcome is not None:
        span['terminal_empty_outcome'] = outcome
        return span
    if binding.partial_record:
        span['preserve_existing'] = True
    span['whole_native_record'] = binding.native_record and not binding.partial_record and len(binding.segment_ids) == 1
    return span


def run_case(name, current, words, turns, *, audio=6, native=True, partial=False, siblings=(),
             obligations=(), outcome=None):
    payload = {'audio_seconds': audio, 'words': words, 'words_provider': 'parakeet',
               'diarization': {'turns': turns}, 'language': 'en'}
    item = WorkItem(name, OWNER, AT, 'encrypted:fixture', audio, 0, timing_store='batch')
    binding = ProjectionBinding(OWNER, 'upload', 'content', (name, *siblings), client_device_id='fixture-device',
                                data_protection_level='standard', target_conversation_id=TARGET,
                                record_origin=True, native_record=native, partial_record=partial)
    policy = ProjectionPolicy(authoritative_labels=True)
    documents = {'conversations/' + TARGET: current}
    span = replacement_span(item, binding, outcome)
    result = {
        'Name': name, 'Unit': item.to_dict(), 'Payload': payload,
        'Binding': {'TargetID': TARGET, 'SegmentIDs': list(binding.segment_ids), 'Native': native, 'Partial': partial},
        'Obligations': list(obligations), 'TerminalEmptyOutcome': outcome or '', 'Steps': [],
    }
    flags = {'RecordedTime': True, 'VendorTurns': True, 'RequireLiveTarget': True, 'ManualEndMarker': True}
    if outcome is not None:
        parts = [(None, None)]
    else:
        parts = projection_parts.split_result(item, payload)
    for index, (part, part_payload) in enumerate(parts):
        if part is None:
            incoming = {'id': TARGET, 'started_at': datetime.fromtimestamp(item.capture_at, timezone.utc),
                        'finished_at': datetime.fromtimestamp(item.capture_at + item.duration_seconds, timezone.utc),
                        'transcript_segments': [], 'data_protection_level': 'standard'}
            built = deepcopy(incoming)
        else:
            incoming = projection.build_incoming(part, binding, part_payload, batch_segment_id=item.segment_id,
                                                 policy=policy)
            built = deepcopy(incoming)
        incoming['_batch_replace_live'] = deepcopy(span)
        incoming['_batch_require_live_target'] = True
        incoming.update(write_span(incoming, arrival_at=NOW))
        transaction = golden.Transaction(documents)
        reads = {'obligations': 0}

        def record_obligations():
            reads['obligations'] += 1
            return tuple(deepcopy(obligations))

        assigned, created, survivors = assignment.assign_in_transaction(
            transaction, transaction.user(), incoming, target_id=TARGET, live_candidate_ids=(),
            decode=deepcopy, encode=deepcopy, invalidate=lambda _: None, full_ids=frozenset(),
            record_obligations=record_obligations,
        )
        result['Steps'].append({
            'PartIndex': index, 'Built': built, 'Span': span,
            'Input': {'OwnerID': OWNER, 'Incoming': incoming, 'Rows': deepcopy(documents), 'TargetID': TARGET,
                      'Now': NOW, 'Policy': flags},
            'Expected': {'ConversationID': assigned['id'], 'Created': created,
                         'Transcript': assigned['transcript_segments'], 'Survivors': survivors,
                         'Changes': transaction.changes},
            # Billed document reads and writes for this part, including the
            # conditional obligation reread. The Go side must stay within 5%.
            'Firestore': {'reads': transaction.reads + reads['obligations'], 'writes': transaction.writes},
        })
        for path, change in transaction.changes.items():
            documents[path] = change['Fields'] if change['Operation'] == 'set' else {**documents[path], **change['Fields']}
    return result


def segment(name, start, end, text, **extra):
    return golden.segment(name, start, end, text=text, speaker_id_scope='live:fixture', **extra)


def cases():
    words = [{'word': 'Remember the quarterly planning discussion.', 'timestamp': [1.25, 4.75]}]
    turns = [{'start': 1, 'end': 5, 'speaker': 'SPEAKER_02'}]
    provisional = segment('provisional-line', 1.5, 4.5, 'Remember the quarterly planing discussion')
    base = dict(record_lane_owner='batch_live_v1', sync_content_revision=3, record_projection_revision=1)
    record = golden.row(TARGET, AT, AT + 5, [provisional], **base)
    # Held sibling: the second unit's interval keeps its provisional text.
    held = segment('held-line', 7.5, 10.5, 'Second unit still waiting.')
    two_units = golden.row(TARGET, AT, AT + 12, [provisional, held], recording=True,
                           v3_manual_end_requested=True, **base)
    # Partial preservation: only demonstrably empty time may be filled.
    partial_words = words + [{'word': 'And review the budget too.', 'timestamp': [5.25, 5.9]}]
    partial_turns = turns + [{'start': 5.1, 'end': 6, 'speaker': 'SPEAKER_03'}]
    partial = golden.row(TARGET, AT, AT + 5, [segment('kept-line', 1.0, 4.9, 'Live text the user saw.')], **base)
    automatic = {'verdict': 'discard', 'decided_by': 'rule'}
    discarded = dict(record, discarded=True, relevance_decision=automatic)
    return [
        run_case('record-provisional-replace', record, words, turns),
        run_case('record-manual-end', dict(record, recording=True, v3_manual_end_requested=True,
                                           v3_pending_since=None), words, turns),
        run_case('record-partial-preserve', partial, partial_words, partial_turns, partial=True),
        # The same row let in by hand after a phone upload moved its end: a whole record that only fills empty time.
        run_case('record-keeps-upload-words', dict(partial, record_keeps_upload_words=True), partial_words, partial_turns),
        run_case('record-held-sibling', two_units, words, turns, siblings=('record-held-sibling-2',)),
        run_case('record-restore-pending', discarded, words, turns,
                 obligations=({'registration_origin': 'restore'},)),
        run_case('record-automatic-discard-revived', discarded, words, turns,
                 obligations=({'registration_origin': 'record'},)),
        run_case('record-terminal-empty', dict(record, transcript_segments=[]), [], [], outcome='silence'),
    ]


def main():
    with (
        patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')),
        patch.dict(os.environ, {'CAPTURE_COVERAGE_MODE': 'off', 'MEDIA_NOISE_MODE': 'off',
                                'SUMMARY_PROJECTION_DEBT_ENABLED': 'true', 'CONVERSATIONS_V3_BATCH_MANUAL_END': 'on'}),
        patch.object(assignment, 'datetime', golden.FixedClock),
        patch.object(live_projection, 'datetime', golden.FixedClock),
        patch.object(triggers, 'datetime', golden.FixedClock),
        patch.object(assignment, 'late_audio_intake_enabled', return_value=True),
        patch.object(assignment.processing_hold, 'enabled', return_value=False),
        patch.object(assignment.merge_before_processing, 'enabled', return_value=False),
        patch.object(assignment, 'occasion_relevance_enabled', return_value=False),
        patch.object(assignment, 'sync_live_dedupe_active_for', return_value=False),
        patch.object(assignment, 'sync_safety_wal_enabled', return_value=False),
        patch.object(assignment, 'live_overlap_enabled', return_value=False),
        patch.object(assignment, 'smart_merge_flatten_enabled', return_value=False),
        patch.object(live_projection, 'stamp_projection_debt',
                     lambda row: summary_delivery.stamp_projection_debt(row, now=AT + 365 * 86400)),
        patch.object(projection, 'cap_dispatch_enabled', return_value=False),
    ):
        values = cases()
    (HERE / 'golden.json').write_text(json.dumps(values, default=lambda value: value.isoformat(),
                                                sort_keys=True, indent=2, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
