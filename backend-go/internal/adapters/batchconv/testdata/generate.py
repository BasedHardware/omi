"""Generate the batchconv emulator parity vectors from Python's assignment and codec."""

from copy import deepcopy
import json
import os
from pathlib import Path
from types import SimpleNamespace
import socket
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ASSIGN = HERE.parents[2] / 'batch' / 'rules' / 'testdata' / 'assign'
sys.dont_write_bytecode = True
sys.path.insert(0, str(ASSIGN))
os.environ.update(ENCRYPTION_SECRET='synthetic-fixture-key-only-0000000', OMI_ENV_STAGE='dev',
                  FIRESTORE_EMULATOR_HOST='127.0.0.1:1')

import generate as reference
from google.cloud import firestore
from database import conversation_recorded_time, conversations
from database.sync_assignment import encode_sync_assignment_plan
from utils import encryption
from utils.conversations import summary_delivery
from utils.home_feed.projection import reveal_display

BLOBS = ('transcript_segments', 'manual_speaker_assignments', 'speaker_match_scores',
         'open_loop_extractions', 'user_corrections')


def from_json(value, key=''):
    if isinstance(value, dict):
        return {k: from_json(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [from_json(child, key) for child in value]
    if isinstance(value, str) and 'T' in value and value.endswith('+00:00'):
        return reference.datetime.fromisoformat(value)
    return value


def read_storage(fields):
    out = deepcopy(fields)
    for name in BLOBS:
        if isinstance(out.get(name), (bytes, str)):
            out[name] = conversations._reveal_json_value(
                out[name], reference.OWNER, name == 'speaker_match_scores' or bool(out.get(name + '_compressed'))
            )
    for segment in out.get('transcript_segments', []):
        if 'speaker_grouping_internal' in segment:
            segment['speaker_grouping_internal'] = json.loads(
                encryption.decrypt(segment['speaker_grouping_internal'], reference.OWNER)
            )
    if 'home_display' in out:
        out['home_display'] = reveal_display(reference.OWNER, out['home_display'])
        out['home_display_version'] = '<opaque>'
    return out


def convert(step, name, protection):
    raw = from_json(step['Input']['Rows'])
    for path, row in raw.items():
        if path.startswith('conversations/') and not row.get('deleted'):
            row['client_processing'] = {'source': 'fixture'}
            row['unrelated'] = {'preserved': True}
    expected = step['Expected']
    outputs = expected.get('Outputs', [expected['ConversationID']])
    logical = from_json(expected['Changes'])
    mutations, stored = {}, {}
    for path, change in logical.items():
        fields = change['Fields']
        current = raw.get(path)
        output = path.startswith('conversations/') and path.split('/')[1] in outputs
        if output and protection:
            fields['data_protection_level'] = protection
        mutation = {'Fields': fields, 'RemoveFields': []}
        mutations[path] = mutation
        encoded = deepcopy(fields)
        if output:
            encoded = encode_sync_assignment_plan(reference.OWNER, None, None, encoded, current)
            if current is not None:
                conversations.clear_client_processing(encoded)
            else:
                encoded.pop('client_processing', None)
        row = deepcopy(current or {}) if change['Operation'] == 'update' else {}
        for key, value in encoded.items():
            if value is firestore.DELETE_FIELD:
                row.pop(key, None)
            else:
                row[key] = value
        stored[path] = read_storage(row)
    return {'Name': name, 'Seed': raw, 'Mutations': mutations, 'Expected': stored, 'Outputs': outputs}


def extra_case(name, incoming, rows, *, target=None, cap=None):
    class Transaction(reference.Transaction):
        def capture(self, op, document, payload):
            self._discard_write(document, payload)
            path = '/'.join(document.document_path[2:])
            self.changes[path] = {'Operation': op, 'Fields': deepcopy(payload)}

    transaction = Transaction(rows)
    assignment = reference.assignment
    with (
        patch.object(assignment, 'smart_merge_flatten_enabled', return_value=True),
        patch.object(assignment, 'SYNC_CONVERSATION_BYTE_BUDGET', cap or assignment.SYNC_CONVERSATION_BYTE_BUDGET),
    ):
        row, _, _ = assignment.assign_in_transaction(
            transaction, transaction.user(), incoming, target_id=target, decode=deepcopy,
            encode=deepcopy, invalidate=lambda _: None,
        )
    outputs = [row['id'], *(out['id'] for out, _ in row.get('_sync_size_rollover_rows', []))]
    return convert({'Input': {'Rows': rows}, 'Expected': {
        'Changes': transaction.changes, 'ConversationID': row['id'], 'Outputs': outputs,
    }}, name, None)


def donor_case():
    a = reference.AT
    r = reference.row
    s = reference.segment
    p = r('canonical', a, a + 8, [s('first', 0, 5)], sync_content_revision=5, structured={}, smart_merge={'role': 'survivor'})
    d = r('donor', a + 8, a + 18, [s('second', 0, 5, text='Donor speech remains recoverable.')],
          sync_content_revision=2, sync_merged_from=['ancestor'], structured={})
    g = dict(id='ancestor', deleted=True, discarded=True, sync_merged_into='donor',
             sync_content_revision=1, sync_bridge_cleaned_revision=1)
    incoming = r('incoming', a + 4, a + 14, [s('third', 0, 6, text='One more ordinary captured line.')])
    entries = [{key: row.get(key) for key in ('id', 'started_at', 'finished_at', 'source', 'client_device_id', 'is_locked')}
               for row in (p, d)]
    return extra_case('donor-and-ancestor', incoming, {
        'conversations/canonical': p, 'conversations/donor': d, 'conversations/ancestor': g,
        'sync_assignment/recent': {'entries': entries},
    }, target='canonical')


def rollover_case():
    a = reference.AT
    segments = [reference.segment(f'line-{i}', i * 10, i * 10 + 5, text=f'Synthetic line {i}. ' + 'x' * 1500)
                for i in range(3)]
    return extra_case('size-rollover', reference.row('rollover', a, a + 26, segments), {}, cap=3400)


def main():
    steps = json.loads((ASSIGN / 'golden.json').read_text())
    selected = {'simple': 'enhanced', 'unbound-live': 'standard', 'manual-correction': 'standard'}
    with (
        patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')),
        patch.object(firestore.DocumentReference, 'get', side_effect=AssertionError('real Firestore read forbidden')),
        patch.object(conversations.users_db, 'first_week_stamp_for', return_value=None),
        patch.object(summary_delivery, 'time', SimpleNamespace(time=reference.NOW.timestamp)),
        patch.object(reference.assignment, 'datetime', reference.FixedClock),
        patch.object(conversation_recorded_time, 'datetime', reference.FixedClock),
        patch.object(reference.assignment, 'late_audio_intake_enabled', return_value=True),
        patch.object(reference.assignment.processing_hold, 'enabled', return_value=False),
        patch.object(reference.assignment.merge_before_processing, 'enabled', return_value=False),
        patch.object(reference.assignment, 'occasion_relevance_enabled', return_value=False),
    ):
        fixtures = [convert(case['Steps'][0], case['Name'], selected[case['Name']])
                    for case in steps if case['Name'] in selected]
        fixtures.extend([donor_case(), rollover_case()])
    assert any('conversations/ancestor' in case['Expected'] for case in fixtures)
    assert any(len(case['Outputs']) > 1 for case in fixtures)
    (HERE / 'python_rows.json').write_text(json.dumps(
        fixtures, sort_keys=True, indent=2, default=reference.datetime.isoformat,
    ) + '\n')


if __name__ == '__main__':
    main()
