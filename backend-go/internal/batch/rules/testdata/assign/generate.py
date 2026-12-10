"""Regenerate with backend/.venv/bin/python from the product checkout.

Runs the serving builders and assignment body against a strict in-memory
transaction. The goldens preserve decoded payloads (before storage protection).
"""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
import json
import os
import socket
import sys

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[5] / 'backend'
sys.path.insert(0, str(BACKEND))
os.environ.update(
    ENCRYPTION_SECRET='synthetic-fixture-key-only-0000000',
    OMI_ENV_STAGE='dev',
    SYNC_MAX_VAD_SEGMENT_SECONDS='300',
)

from config.policy import ProjectionPolicy
from utils.batch_pipeline import live_projection, projection, projection_parts
from utils.batch_pipeline.contracts import ProjectionBinding, WorkItem
from utils.batch_pipeline.shadow_transaction import ShadowTransaction
from utils.conversations import summary_delivery
from utils.conversations.recorded_time import write_span
from utils.conversations.v3 import triggers
from utils.sync import assignment
from utils.sync.capture import chunk_identity

AT = 1700000400
NOW = datetime.fromtimestamp(AT + 1000, timezone.utc)
OWNER = 'synthetic-owner'
LEXICAL_TEXT = 'Remember to send the revised quarterly planning document tomorrow morning.'
CAPTURE_ROOT = 'f60e96fb-808c-43d5-a660-dbf10cd6c47a'


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz is not None else NOW.replace(tzinfo=None)


class Transaction(ShadowTransaction):
    def __init__(self, documents):
        super().__init__(OWNER, lambda path, fields, timeout: documents.get('/'.join(path[2:])), clock=lambda: 0)
        self.changes = {}

    def capture(self, op, reference, payload):
        self._discard_write(reference, payload)
        path = '/'.join(reference.document_path[2:])
        assert path not in self.changes
        self.changes[path] = {'Operation': op, 'Fields': deepcopy(payload)}

    def set(self, reference, payload):
        self.capture('set', reference, payload)

    def update(self, reference, payload):
        self.capture('update', reference, payload)


def segment(name, start, end, **extra):
    return {
        'id': name, 'start': start, 'end': end, 'text': 'Remember the quarterly planning discussion.',
        'speaker': 'SPEAKER_00', 'speaker_id': 4, 'is_user': False, 'person_id': None, **extra,
    }


def row(cid, start, end, segments, **extra):
    return {
        'id': cid, 'created_at': datetime.fromtimestamp(start, timezone.utc),
        'started_at': datetime.fromtimestamp(start, timezone.utc),
        'finished_at': datetime.fromtimestamp(end, timezone.utc),
        'source': 'omi', 'client_device_id': 'fixture-device', 'is_locked': False,
        'transcript_segments': segments, 'status': 'completed', 'data_protection_level': 'standard', **extra,
    }


def run_case(name, *, rows=(), target='', live=(), candidate='', cuts=None, replacement=None,
             dedupe=False, multipart=False, v3=False, authoritative=True, flatten=False, full_ids=()):
    second = [{'word': 'Review each department proposal tomorrow.', 'timestamp': [200.25, 203.75]}]
    words = [{'word': 'Remember the quarterly planning discussion.', 'timestamp': [1.25, 4.75]}]
    if name == 'dedupe-live-lexical':
        words[0]['word'] = LEXICAL_TEXT
    turns = [{'start': 1, 'end': 5, 'speaker': 'SPEAKER_02'}]
    audio = 6
    if multipart:
        audio = 204
        words += second
        turns += [{'start': 200, 'end': 204, 'speaker': 'SPEAKER_03'}]
    if name == 'record-abstain':
        words = [
            {'word': 'Remember the quarterly', 'timestamp': [1.25, 2.75]},
            {'word': 'planning discussion.', 'timestamp': [2.75, 4.75]},
        ]
        turns = [{'start': 1, 'end': 2.75, 'speaker': 'SPEAKER_02'},
                 {'start': 2.75, 'end': 5, 'speaker': 'SPEAKER_03'}]
    payload = {'audio_seconds': audio, 'words': words, 'words_provider': 'parakeet',
               'diarization': {'turns': turns}, 'language': 'en'}
    if multipart:
        payload['speech_spans'] = [{'start': 1, 'end': 5}, {'start': 200, 'end': 204}]
        payload['speech_seconds'] = 8
    item = WorkItem(name, OWNER, AT, 'encrypted:fixture', audio, 0, timing_store='batch')
    binding = ProjectionBinding(OWNER, 'upload', 'content', (name,), client_device_id='fixture-device',
                                data_protection_level='standard', record_origin=replacement is not None)
    policy = ProjectionPolicy(authoritative_labels=authoritative)
    documents = {'conversations/' + item['id']: item for item in rows}
    parts = projection_parts.split_result(item, payload)
    result = {'Name': name, 'Unit': item.to_dict(), 'Payload': payload, 'Authoritative': authoritative, 'Steps': []}
    flags = {'LiveOverlap': bool(live), 'LiveDedupe': dedupe, 'SafetyWAL': dedupe,
             'RecordedTime': True, 'V3': v3, 'VendorTurns': True, 'Flatten': flatten}
    for index, (part, part_payload) in enumerate(parts):
        incoming = projection.build_incoming(part, binding, part_payload, batch_segment_id=item.segment_id, policy=policy)
        built = deepcopy(incoming)
        if name == 'dedupe-live-lexical':
            incoming['capture_evidence'] = lexical_input_evidence(incoming['transcript_segments'][0]['id'])
        if v3:
            triggers.mark_new(OWNER, incoming)
        if cuts is not None:
            incoming[assignment.END_CUTS_KEY] = cuts
        if replacement is not None:
            incoming['_batch_replace_live'] = replacement
        incoming.update(write_span(incoming, arrival_at=NOW))
        transaction = Transaction(documents)
        with (
            patch.object(assignment, 'sync_live_dedupe_active_for', return_value=dedupe),
            patch.object(assignment, 'sync_safety_wal_enabled', return_value=dedupe),
            patch.object(assignment, 'live_overlap_enabled', return_value=bool(live)),
            patch.object(assignment, 'smart_merge_flatten_enabled', return_value=flatten),
        ):
            assigned, created, survivors = assignment.assign_in_transaction(
                transaction, transaction.user(), incoming, candidate_id=candidate or None,
                target_id=target or None, live_candidate_ids=tuple(live),
                decode=deepcopy, encode=deepcopy, invalidate=lambda _: None, full_ids=frozenset(full_ids),
            )
        result['Steps'].append({
            'PartIndex': index, 'Built': built,
            'Input': {'OwnerID': OWNER, 'Incoming': incoming, 'Rows': deepcopy(documents), 'TargetID': target,
                      'CandidateID': candidate, 'LiveCandidateIDs': list(live), 'Now': NOW, 'Policy': flags,
                      'FullIDs': list(full_ids)},
            'Expected': {'ConversationID': assigned['id'], 'Created': created,
                         'Transcript': assigned['transcript_segments'], 'Survivors': survivors,
                         'Changes': transaction.changes},
        })
        for path, change in transaction.changes.items():
            if change['Operation'] == 'set':
                documents[path] = change['Fields']
            else:
                documents[path] = {**documents[path], **change['Fields']}
    return result


def lexical_input_evidence(segment_id):
    return {
        'version': 1, 'capability': 'source_position', 'origin': 'sync_vad', 'coverage': 'mapped',
        'receipts': [{
            'segment_id': segment_id, 'capture_root': CAPTURE_ROOT, 'clock_epoch': 0,
            'rate_hz': 16000, 'channel': 'mono', 'source_start_frame': 1, 'source_end_frame': 100,
            'source_start_offset': 4, 'source_end_offset': 0,
        }],
    }


def lexical_live_evidence():
    run = {
        'capture_root': CAPTURE_ROOT, 'clock_epoch': 0, 'rate_hz': 16000, 'channel': 'mono',
        'source_frame_start': 0, 'source_frame_end': 200,
        'decoded_sample_start': 0, 'decoded_sample_end': 64000, 'samples_per_frame': 320,
        'receipt_wall_start': AT, 'receipt_wall_end': AT + 4,
    }
    return {
        'version': 1, 'capability': 'source_position', 'origin': 'live', 'coverage': 'mapped',
        'proof': 'committed_transcript_v1', 'conflicts': 0, 'runs': [run],
        'lifetime': {'version': 1, 'complete': True, 'conflicts': 0, 'history': [run]},
    }


def cases():
    live = row('live', AT, AT + 5, [segment('live-line', 1.25, 4.75)], sync_live_target=True, has_content=True, status='in_progress')
    receipt = {'segments': {'old-line': {'is_user': False, 'person_id': 'synthetic-person', 'generation': 1}}}
    old = segment('old-line', 1.25, 4.75)
    corrected = row('corrected', AT, AT + 5, [old], manual_speaker_assignments=receipt, sync_content_revision=2)
    record = row('record', AT, AT + 5, [dict(old, text='Remember the quarterly planning discussion!')],
                 manual_speaker_assignments=receipt, record_lane_owner='batch_live_v1')
    before = row('before-end', AT - 20, AT - 5, [segment('before-line', 5, 10)], sync_content_revision=1)
    donor = row('donor', AT - 18, AT - 8, [segment('donor-line', 3, 8, text='Prior project speech.')],
                sync_content_revision=2, sync_merged_from=['inherited'])
    inherited = row('inherited', AT - 18, AT - 15, [], sync_content_revision=2,
                    deleted=True, discarded=True, sync_merged_into='donor')
    survivor = dict(live, smart_merge={'role': 'survivor'})
    claim = {
        'conversation_id': 'card',
        'start': datetime.fromtimestamp(AT - 15, timezone.utc),
        'end': datetime.fromtimestamp(AT - 10, timezone.utc),
    }
    custody_donor = dict(donor, recording=True, claims=[claim], sync_merged_from=[])
    custody_survivor = row('custody', AT - 30, AT - 20, [segment('other', 1, 5, text='An earlier meeting.')],
                           recording=True, sync_content_revision=1)
    custody_card = row('card', AT - 18, AT - 5, donor['transcript_segments'],
                       v3_derived=True, v3_recording_ids=['donor'])
    replacement = {'start': AT, 'end': AT + 6}
    full_id = chunk_identity(OWNER, 'omi', 'fixture-device', False, AT)
    return [
        run_case('simple'),
        run_case('unbound-live', rows=[dict(live, transcript_segments=[segment('live-line', 1, 4, text='Other text.')])],
                 live=['live']),
        run_case('multipart-restart', multipart=True, v3=True),
        run_case('manual-correction', rows=[corrected], target='corrected', authoritative=False),
        run_case('record-remap', rows=[record], target='record', replacement=replacement),
        run_case('record-abstain', rows=[record], target='record', replacement=replacement),
        run_case('dedupe-live', rows=[dict(live, transcript_segments=[segment(
            'live-line', 1.25, 4.75, speaker_id_scope='sync:dedupe-live'
        )])], target='live', dedupe=True, authoritative=False),
        run_case('dedupe-live-lexical', rows=[dict(
            live, capture_evidence=lexical_live_evidence(),
            transcript_segments=[segment('live-line', 1.25, 4.75, text=LEXICAL_TEXT, speaker_id_scope='live:fixture')],
        )], target='live', dedupe=True),
        run_case('ancestor-flatten', rows=[donor, inherited, survivor], target='live', candidate='donor', flatten=True),
        run_case('v3-custody', rows=[custody_donor, custody_survivor, custody_card], target='custody', candidate='donor'),
        run_case('size-rollover', rows=[dict(before, id=full_id)], full_ids=[full_id]),
        run_case('manual-end', rows=[before], candidate='before-end',
                 cuts=[datetime.fromtimestamp(AT - 2, timezone.utc), None]),
    ]


def main():
    # A test failure is preferable to any outbound connection.
    with (
        patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')),
        patch.dict(os.environ, {'CAPTURE_COVERAGE_MODE': 'off', 'MEDIA_NOISE_MODE': 'off',
                                'SUMMARY_PROJECTION_DEBT_ENABLED': 'true'}),
        patch.object(assignment, 'datetime', FixedClock),
        patch.object(live_projection, 'datetime', FixedClock),
        patch.object(triggers, 'datetime', FixedClock),
        patch.object(triggers, '_mark_resolved', triggers._mark_resolved.__wrapped__),
        patch.object(triggers, 'conversations_v3_enabled', return_value=True),
        patch.object(triggers, 'v3_intake_held_out', return_value=False),
        patch.object(assignment, 'late_audio_intake_enabled', return_value=True),
        patch.object(assignment.processing_hold, 'enabled', return_value=False),
        patch.object(assignment.merge_before_processing, 'enabled', return_value=False),
        patch.object(assignment, 'occasion_relevance_enabled', return_value=False),
        patch.object(live_projection, 'stamp_projection_debt',
                     lambda row: summary_delivery.stamp_projection_debt(row, now=AT + 365 * 86400)),
        patch.object(projection, 'cap_dispatch_enabled', return_value=False),
    ):
        values = cases()
    (HERE / 'golden.json').write_text(json.dumps(values, default=lambda value: value.isoformat(),
                                                sort_keys=True, indent=2, ensure_ascii=False) + '\n')


if __name__ == '__main__':
    main()
