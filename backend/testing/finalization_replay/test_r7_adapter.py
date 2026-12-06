"""Regression coverage for R7 fixture transport and report handling."""

import json
import stat
from types import SimpleNamespace
from unittest.mock import Mock
import zlib

import httpx
import pytest

from testing.finalization_replay.gateway_v2 import is_notes_submission, ledger_path
from testing.finalization_replay.providers import provider_server
from testing.finalization_replay.r7_adapter import align_frozen_scope_seed, write_stock_observations
from testing.finalization_replay.r7_assignment import PRIVACY_COUNTERS, _assignment_row, privacy_operations
from testing.finalization_replay.r7_report import (
    ARCHIVED_TOTALS,
    assignment_index_report,
    assignment_report,
    audit_entrypoints,
    gateway_report,
    pair_cases,
)


def assignments():
    return [
        {
            'case': f'fixture-{i}',
            'reads': 5 + (7 if i == 0 else 0),
            'writes': 6 + (5 if i == 0 else 0),
            'deletes': 0,
            'provider_calls': 0,
            'hold_pending': True,
        }
        for i in range(42)
    ]


def test_assignment_requires_per_case_parity_and_archived_totals():
    python = assignments()
    go = assignments()
    report = assignment_report({'python': python, 'go': go})
    assert report['status'] == 'pass'
    assert report['totals'] == {'python': ARCHIVED_TOTALS, 'go': ARCHIVED_TOTALS}
    go[0]['hold_pending'] = False
    assert assignment_report({'python': python, 'go': go})['status'] == 'blocked'
    go[0]['hold_pending'] = True
    go[0]['reads'] -= 1
    go[1]['reads'] += 1
    assert assignment_report({'python': python, 'go': go})['status'] == 'blocked'


def test_assignment_index_compares_serving_day_keys_and_entry_contents():
    recent = [{'id': 'fixture'}]
    day = '2026-12-03'
    python = {'recent': recent, day: recent}
    reports = assignment_index_report(
        [
            {
                'name': name,
                'assignment': {'python': {'assignment_index': python}},
                'go': {'held_assignment': {'assignment_index': go}},
            }
            for name, go in [
                ('same', python),
                ('missing-day', {'recent': recent}),
                ('different-entry', python | {day: [{'id': 'other'}]}),
                ('missing-checkpoint', None),
            ]
        ]
    )
    assert reports['matched_cases'] == 1
    assert [case['differing_keys'] for case in reports['cases']] == [[], [day], [day], [day, 'recent']]


def test_pairing_refuses_mismatched_case_order():
    with pytest.raises(ValueError, match='different case names'):
        pair_cases({'python': [{'name': 'one'}], 'go': [{'name': 'two'}]}, [{'case': 'one'}])


def test_frozen_case_037_receives_only_the_retained_segment_scope():
    case = {
        'name': 'revision-two-segment-transcript',
        'conversation_id': 'case-037',
        'document': {'transcript_segments': [{'speaker_id': 3}, {'speaker_id': 3}]},
    }
    untouched = {'name': 'other', 'document': {'transcript_segments': [{'speaker_id': 3}]}}
    align_frozen_scope_seed([case, untouched])
    assert case['document']['transcript_segments'] == [
        {'speaker_id': 3, 'speaker_id_scope': 'legacy-conversation:case-037:3'},
        {'speaker_id': 3},
    ]
    assert untouched['document']['transcript_segments'] == [{'speaker_id': 3}]


def test_privacy_comparison_meters_assignment_and_lifecycle_once_per_lane():
    def cost(reads, writes, deletes):
        return {'firestore_operations': dict(zip(PRIVACY_COUNTERS.values(), (reads, writes, deletes), strict=True))}

    empty = {'exists': False, 'fields': {}}
    fresh = {'exists': True, 'fields': {'memo_token': '123e4567e89b42d3a456426614174000'}}
    sides = {'python': [], 'go': []}
    assignment = []
    for index in range(42):
        name = f'fixture-{index}'
        counts = {'reads': index + 1, 'writes': 2, 'deletes': 3}
        phase = {'privacy_operations': counts, 'memo_rotations_observed': 1}
        assignment.append({'case': name, 'python': phase, 'go': phase})
        sides['python'].append(
            {
                'name': name,
                'errors': {},
                'python': {
                    'cost': cost(5, 6, 7),
                    'before_erasure': {'cost': cost(2, 3, 4)},
                    'batch_pipeline_privacy': {'seed': fresh, 'final': fresh},
                },
            }
        )
        sides['go'].append(
            {
                'name': name,
                'errors': {},
                'go': {
                    'cost': cost(index + 6, 8, 10),
                    'before_erasure': {'cost': cost(index + 3, 5, 7)},
                    'batch_pipeline_privacy': {'seed': empty, 'final': fresh},
                    'privacy_memo_witness': {'assignment_phase': 1, 'lifecycle_phase': 0},
                },
            }
        )

    paired = pair_cases(sides, assignment)
    assert len(paired) == 42
    for original, case in zip(sides['python'], paired, strict=True):
        privacy = case['privacy_document']
        for checkpoint in ('final', 'before_erasure'):
            phase = privacy[checkpoint]
            assert phase['python']['old'] != phase['python']['new']
            assert phase['go']['old'] == phase['go']['new'] == phase['python']['new']
            python = case['python'] if checkpoint == 'final' else case['python']['before_erasure']
            assert privacy_operations(python['cost']['firestore_operations']) == phase['python']['new']
        assert privacy_operations(original['python']['cost']['firestore_operations']) == {
            'reads': 5,
            'writes': 6,
            'deletes': 7,
        }
        assert privacy['memo_witness']['python'] == {'assignment_phase': 1, 'lifecycle_phase': 0}
        assert privacy['memo_witness']['go'] == {'assignment_phase': 1, 'lifecycle_phase': 0}

    failed = sides['go'][0]
    failed['errors'] = {'go': 'RuntimeError'}
    failed['go'].pop('batch_pipeline_privacy')
    failed['go'].pop('privacy_memo_witness')
    report = pair_cases(sides, assignment)[0]
    assert report['errors'] == {'go': 'RuntimeError'}
    assert 'go' not in report['privacy_document']['memo_witness']


def test_stock_export_keeps_comparator_evidence_and_drops_frozen_diagnostics(tmp_path):
    frozen_diagnostics = {
        'episode_attach_memo_expected': True,
        'episode_attach_memo_failure_reason': '',
        'episode_attach_memo_valid': True,
        'batch_privacy_operation_sources': [],
    }
    pre_wipe = {'conversation': {'title': 'synthetic'}, 'cost': {'measured': True}}
    python = {
        **frozen_diagnostics,
        'before_erasure': pre_wipe | frozen_diagnostics,
        'gateway_r7': {'own_key_fixture': False},
        'status': 'completed',
    }
    checkpoint = {'recent': [{'id': 'synthetic'}], '2026-12-03': [{'id': 'synthetic'}]}
    python['scope_witness'] = {'seed': {}}
    observations = [
        {
            'name': 'synthetic',
            'errors': {},
            'assignment': {'python': {'assignment_index': checkpoint}},
            'python': python,
            'go': {'status': 'completed', 'held_assignment': {'assignment_index': checkpoint}},
        }
    ]
    path = tmp_path / 'stock.json'
    write_stock_observations(path, observations, 'a' * 40, 'b' * 64)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {
        'commit_sha': 'a' * 40,
        'corpus_sha256': 'b' * 64,
        'cases': [
            {
                'name': 'synthetic',
                'errors': {},
                'python': {
                    'before_erasure': pre_wipe,
                    'status': 'completed',
                    'assignment_index_checkpoint': checkpoint,
                },
                'go': {'status': 'completed', 'assignment_index_checkpoint': checkpoint},
            },
        ],
    }
    assert python['before_erasure']['episode_attach_memo_valid'] is True


def test_assignment_decodes_the_stored_transcript_before_ingesting():
    transcript = [{'text': 'synthetic text', 'start': 0, 'end': 1}]
    stored = {
        'transcript_segments': zlib.compress(json.dumps(transcript).encode()),
        'transcript_segments_compressed': True,
        'sync_content_revision': 2,
    }
    row = _assignment_row(
        {'name': 'compressed-fixture'}, SimpleNamespace(cid='fixture'), Mock(return_value=stored), Mock()
    )
    assert row['transcript_segments'][0]['text'] == transcript[0]['text']
    assert 'transcript_segments_compressed' not in row
    assert 'sync_content_revision' not in row


def test_fixture_gateway_preserves_keyed_route_body_and_receipt_headers():
    gateway = Mock()
    gateway.forward.return_value = 409, {'Retry-After': '2'}, b'{}'
    with provider_server() as fixture, httpx.Client(trust_env=False) as client:
        fixture.gateway = gateway
        root = f'http://127.0.0.1:{fixture.server_port}'
        path = '/v1/chat/completions/operations-v2'
        reply = client.post(root + path, content=b'{"test": true}', headers={'Idempotency-Key': 'fixture'})
        assert (reply.status_code, reply.headers['retry-after']) == (409, '2')
        method, target, headers, body = gateway.forward.call_args.args
        assert (method, target, headers['Idempotency-Key'], body) == ('POST', path, 'fixture', b'{"test": true}')
        client.get(root + path + '/fixture')
        method, target, _, body = gateway.forward.call_args.args
        assert (method, target, body) == ('GET', path + '/fixture', None)


def test_native_notes_v2_evidence_requires_keyed_structure_post():
    route = '/v1/chat/completions/operations-v2'
    assert is_notes_submission('POST', route, 'omi:auto:conv-structure', 'fixture')
    assert not is_notes_submission('POST', route.removesuffix('-v2'), 'omi:auto:conv-structure', 'fixture')
    assert not is_notes_submission('POST', route, 'omi:auto:conv-structure', None)
    assert ledger_path('llm_gateway_attempts/attempt')
    assert ledger_path('users/replay-one/llm_gateway_idempotency_results/result')
    assert not ledger_path('users/replay-one/conversations/recording')


def test_gateway_report_preserves_metered_delta_when_attribution_is_incomplete():
    evidence = {
        'gateway_operations': {'reads': 0, 'writes': 1, 'deletes': 0},
        'finalization_operations': {'reads': 5, 'writes': 0, 'deletes': 0},
        'upstream_provider_calls': 1,
        'accounting_drained': True,
        'v2_notes_posts': 0,
        'own_key_fixture': False,
    }
    python = {
        'gateway_r7': evidence,
        'status': 'completed',
        'replay_entrypoints': ['python_fixture'],
        'firestore_read_sources': [{'count': 5, 'path': 'users/replay-one', 'call_site': 'database.users::read'}],
    }
    go = {
        'gateway_r7': evidence | {'upstream_provider_calls': 2},
        'status': 'completed',
        'replay_entrypoints': ['go_fixture'],
    }
    report = gateway_report(
        [{'name': 'fixture', 'errors': {}, 'python': python, 'go': go, 'assignment': {'python': {}}}],
        {'default': {'python': ['python_fixture'], 'go': ['go_fixture']}, 'shortcuts': {}, 'overrides': {}, 'rule': ''},
    )
    assert report['status'] == 'invalid'
    assert report['measurement_status'] == 'blocked'
    assert report['complete_pairs'] == 1
    assert report['cases'][0]['errors'] == {'go': 'UnexplainedFirestoreRead'}
    assert report['cases'][0]['go_provider_call_increase'] == 1


def test_gateway_report_gates_aggregate_operations_and_per_case_provider_calls():
    evidence = {
        'gateway_operations': {'reads': 0, 'writes': 0, 'deletes': 0},
        'finalization_operations': {'reads': 0, 'writes': 0, 'deletes': 0},
        'upstream_provider_calls': 1,
        'accounting_drained': True,
        'v2_notes_posts': 0,
        'own_key_fixture': False,
    }

    def observation(writes, calls=1):
        return {
            'status': 'completed',
            'gateway_r7': evidence
            | {
                'finalization_operations': {'reads': 0, 'writes': writes, 'deletes': 0},
                'upstream_provider_calls': calls,
            },
        }

    cases = [
        {'name': 'one', 'errors': {}, 'python': observation(2), 'go': observation(3), 'assignment': {'python': {}}},
        {'name': 'two', 'errors': {}, 'python': observation(4), 'go': observation(2), 'assignment': {'python': {}}},
    ]
    contract = {'default': {'python': [], 'go': []}, 'shortcuts': {}, 'overrides': {}, 'rule': ''}
    report = gateway_report(cases, contract)
    assert report['operation_budget'] == {'status': 'pass', 'units': 2, 'python_total': 6, 'go_total': 5}
    assert report['cases'][0]['go_operation_increase'] == 1
    assert report['measurement_status'] == 'pass'

    cases[0]['go'] = observation(5)
    assert gateway_report(cases, contract)['operation_budget']['status'] == 'blocked'

    cases[0]['go'] = observation(3, calls=0)
    assert gateway_report(cases, contract)['measurement_status'] == 'blocked'


def test_entrypoint_audit_requires_fresh_assignment_and_serving_refusal():
    contract = {
        'default': {'go': ['go_held'], 'python': ['python_serving']},
        'shortcuts': {},
        'overrides': {},
        'rule': '',
    }
    held = {
        'source_existed_before_assignment': False,
        'owner_present_at_assignment': False,
        'hold_pending_at_assignment': True,
        'source_revision': 1,
        'outbox_key': 'synthetic-key',
        'byok_serving_refusal': True,
        'stored_byok_active': True,
        'admission_posts': 0,
    }
    case = {
        'name': 'own-key-case',
        'python': {'replay_entrypoints': ['python_serving']},
        'go': {'replay_entrypoints': ['go_held'], 'held_assignment': held, 'gateway_r7': {'own_key_fixture': True}},
    }
    report = {'cases': [{}]}
    audit_entrypoints(report, [case], contract)
    assert report['entrypoint_audit'] == 'pass'
    held['owner_present_at_assignment'] = True
    audit_entrypoints(report, [case], contract)
    assert [violation['problem'] for violation in report['entrypoint_violations']] == ['missing_fresh_held_assignment']
    held['owner_present_at_assignment'] = False
    held['admission_posts'] = 1
    case['go']['replay_entrypoints'].append('go_extra_shortcut')
    audit_entrypoints(report, [case], contract)
    assert [violation['problem'] for violation in report['entrypoint_violations']] == [
        'incomplete_serving_admission',
        'entrypoint_mismatch',
    ]
