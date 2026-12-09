"""Replay gate must detect regressions and never export unapproved metadata."""

from copy import deepcopy
from dataclasses import replace
import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from testing.batch_replay.capture import JOB_FIELDS, RESULT_FIELDS, ReadOnlyFirestore, sanitize
from testing.batch_replay.gate import compare, count_synthetic_failures
from testing.batch_replay.runner import geometry_boundaries, replay
from testing.batch_replay import runner as replay_runner


def test_capture_constructs_allowlist_and_hashes_related_identities():
    salt = b'synthetic-per-corpus-salt'
    digest = lambda value: hmac.new(salt, value.encode(), hashlib.sha256).hexdigest() if value else None

    class NoGeometryReads(dict):
        def get(self, key, *args):
            if key in {'speech_spans', 'manifest'}:
                raise AssertionError('capture must not inspect nested geometry')
            return super().get(key, *args)

    job = NoGeometryReads(
        {
            'owner_id': 'private-owner',
            'duration_seconds': 1,
            'conversation_id': 'private-target',
            'transcript': 'must not escape',
            'email': 'must not escape',
            'retry_at': 'private-clock',
            'fresh_capture': False,
            'projection_binding': {'target_conversation_id': 'private-target'},
            'speech_spans': [{'start': 0.0, 'end': 1.0, 'text': 'must not escape'}],
            'manifest': {
                'references': [
                    {'start_frame': 0, 'offset_frame': 2, 'frames': 3, 'source_frames': 5, 'path': 'must not escape'}
                ]
            },
        }
    )
    entry = {
        'segment_id': 'private-unit',
        'previous_segment_id': 'private-predecessor',
        'projection_state': 'unknown-private-value',
    }
    unit = sanitize(
        job,
        entry,
        {'projection_watermark': 'private-predecessor'},
        {'status': 'completed', 'discarded': True, 'name': 'must not escape'},
        digest,
    )
    output = json.dumps(unit)
    assert 'private-' not in output and 'must not escape' not in output
    assert unit['target'] == unit['conversation'] == digest('private-target')
    assert unit['previous'] == unit['watermark']
    assert unit['projection_state'] == 'other' and unit['retry_present'] is True
    assert unit['lane'] == 'backfill'
    assert unit['references'] is None and unit['spans'] is None
    # A late provider upload stamped fresh for the merge keeps the backfill conflict lane.
    late = sanitize(
        {'owner_id': 'o', 'duration_seconds': 1, 'fresh_capture': True, 'late_upload': True}, entry, {}, {}, digest
    )
    on_time = sanitize({'owner_id': 'o', 'duration_seconds': 1, 'fresh_capture': True}, entry, {}, {}, digest)
    assert late['lane'] == 'backfill' and on_time['lane'] == 'fresh'


def test_rpc_masks_never_request_arrays_with_nested_text_or_paths():
    client = ReadOnlyFirestore.__new__(ReadOnlyFirestore)
    client.root = 'https://firestore.googleapis.com/v1/projects/based-hardware/databases/omi-uc1/documents'
    calls = []
    client.post = lambda operation, body: calls.append((operation, body)) or []
    client.latest(RESULT_FIELDS, 2000)
    client.read(['batch_pipeline_prod_jobs/synthetic'], JOB_FIELDS)
    fields = [row['fieldPath'] for row in calls[0][1]['structuredQuery']['select']['fields']]
    fields += calls[1][1]['mask']['fieldPaths']
    assert not any('speech_spans' in field or 'manifest' in field or 'references' in field for field in fields)


def test_fixture_only_synthetic_boundary_failure_is_always_blocking():
    report = {'exceptions': {}, 'chain_blocks': [], 'boundaries': {'failures': []}}
    incidents = deepcopy(report)
    incidents['boundaries']['failures'] = [{'case': 'fixture-only', 'exception': 'ValueError'}]
    assert count_synthetic_failures(report, incidents) == 1


def test_gate_detects_known_exception_spreading_and_chain_backlog_growth():
    baseline = {
        'exceptions': {'vad:ValueError:validator': 1},
        'unit_issues': {'a': ['vad:ValueError:validator']},
        'chain_blocks': [{'owner': 'owner', 'head': 'a', 'blocked_units': 1}],
    }
    candidate = deepcopy(baseline)
    candidate['unit_issues']['b'] = ['vad:ValueError:validator']
    candidate['chain_blocks'][0]['blocked_units'] = 2
    delta = compare(candidate, baseline)
    assert delta['regression'] and delta['new_unit_failures'] == {'b': ['vad:ValueError:validator']}
    assert len(delta['new_chain_blocks']) == 1 and not delta['new_exception_sites']
    assert not compare(baseline, baseline)['regression']


def test_gate_detects_repeated_exception_on_the_same_unit():
    baseline = {
        'exceptions': {'walk:ValueError:site': 1},
        'unit_issues': {'a': ['walk:ValueError:site']},
        'unit_exception_counts': {'a': {'walk:ValueError:site': 1}},
        'chain_blocks': [],
    }
    candidate = deepcopy(baseline)
    candidate['exceptions']['walk:ValueError:site'] = 2
    candidate['unit_exception_counts']['a']['walk:ValueError:site'] = 2
    delta = compare(candidate, baseline)
    assert delta['regression'] and delta['increased_unit_exception_counts']['a']


def test_gate_accepts_an_earlier_head_fix_that_exposes_a_later_existing_block():
    baseline = {
        'exceptions': {},
        'unit_issues': {},
        'chain_blocks': [{'owner': 'owner', 'head': 'a', 'blocked_units': 3, 'units': ['a', 'b', 'c']}],
    }
    candidate = {
        'exceptions': {},
        'unit_issues': {},
        'chain_blocks': [{'owner': 'owner', 'head': 'b', 'blocked_units': 2, 'units': ['b', 'c']}],
    }
    assert not compare(candidate, baseline)['regression']
    baseline['exceptions']['walk:Conflict:known'] = 1
    candidate['exceptions']['walk:Conflict:known'] = 1
    candidate['unit_issues']['b'] = ['walk:Conflict:known']
    assert not compare(candidate, baseline)['regression']
    assert compare(candidate, baseline)['newly_reached_known_failures'] == {'b': ['walk:Conflict:known']}
    candidate['exceptions']['walk:ValueError:new'] = 1
    candidate['unit_issues']['b'].append('walk:ValueError:new')
    assert compare(candidate, baseline)['regression']


def test_boundary_oracle_rejects_validators_that_accept_invalid_geometry():
    source = SimpleNamespace(MAGIC=b'synthetic', materialize=lambda *args: b'')

    def item(sid, owner, capture, uri, duration, priority, **kwargs):
        return SimpleNamespace(owner_id=owner, capture_at=capture, **kwargs)

    result = geometry_boundaries([{'duration': 1.0}], lambda *args: [], source, item, None)
    assert result['expected_rejections'] == 0
    assert len(result['failures']) == 4
    assert all(failure['exception'] == 'MissingExpectedRejection' for failure in result['failures'])


def test_boundary_quantiles_preserve_observed_duration_frequency():
    source = SimpleNamespace(MAGIC=b'synthetic', materialize=lambda *args: b'')
    item = lambda sid, owner, capture, uri, duration, priority, **kwargs: SimpleNamespace(
        owner_id=owner, capture_at=capture, **kwargs
    )
    units = [{'duration': value} for value in [1.0] * 90 + [30.0] * 9 + [600.0]]
    result = geometry_boundaries(units, lambda *args: [], source, item, None)
    points = {point['quantile']: point['duration'] for point in result['quantiles']}
    assert points[0.5] == points[0.9] == 1.0 and points[0.99] == 30.0


@pytest.fixture
def backend_tree():
    # Product imports belong to setup, just as backend conftest's other
    # service fixtures; the measured assertions below exercise replay itself.
    backend = Path(__file__).resolve().parents[2]
    replay({'units': []}, backend)
    return backend


def test_current_incident_shapes_clear(backend_tree):
    backend = backend_tree
    corpus = json.loads((backend / 'testing/batch_replay/regressions.json').read_text())
    healthy = replay(corpus, backend)
    assert healthy['persisted'] == len(corpus['units'])
    assert not healthy['exceptions'] and not healthy['chain_blocks']
    assert healthy['coverage']['followup_exercised'] == len(corpus['units'])
    assert healthy['coverage']['source_validated'] == len(corpus['units'])
    assert healthy['worker_results']['word-clock-eof'] == {
        'outcome': 'success',
        'persisted': True,
        'word_timestamps': [[0.1, 0.5]],
    }


def test_worker_clock_failure_is_recorded_and_blocks_projection(backend_tree):
    corpus = json.loads((backend_tree / 'testing/batch_replay/regressions.json').read_text())
    corpus['units'] = [unit for unit in corpus['units'] if 'worker_words' in unit]
    corpus['units'][0]['worker_words'][0]['timestamp'] = [0.6, 0.7]
    result = replay(corpus, backend_tree)
    assert result['persisted'] == 0
    assert result['worker_results']['word-clock-eof'] == {
        'persisted': False,
        'stage': 'word_clocks',
        'reason': 'word_clock',
    }
    assert result['unit_issues']['word-clock-eof'] == ['word_clocks:ValidationFailureWork:word_clock']
    assert result['chain_blocks'][0]['blocked_units'] == 1


@pytest.mark.parametrize('mutation', ['clock', 'outcome'])
def test_worker_oracle_rejects_valid_but_wrong_persisted_result(backend_tree, monkeypatch, mutation):
    original = replay_runner.replay_worker_words

    def wrong_result(item, words):
        results, saved = original(item, words)
        if mutation == 'clock':
            saved[0]['words'][0]['timestamp'][1] = 0.49
        else:
            results[0] = replace(results[0], outcome='silence')
        return results, saved

    monkeypatch.setattr(replay_runner, 'replay_worker_words', wrong_result)
    corpus = json.loads((backend_tree / 'testing/batch_replay/regressions.json').read_text())
    corpus['units'] = [unit for unit in corpus['units'] if 'worker_words' in unit]
    result = replay(corpus, backend_tree)
    assert result['persisted'] == 0
    assert result['exceptions'] == {'worker_oracle:WorkerResultMismatch:expected_outcome_and_clocks': 1}
    assert result['chain_blocks'][0]['blocked_units'] == 1
    assert count_synthetic_failures(result, result) > 0


def test_selected_snapshot_cannot_replace_replay_transaction_rules(backend_tree, monkeypatch):
    from tests.unit.fixtures import strict_firestore_transaction as selected_fixture

    def refuse_selected_fixture(*args, **kwargs):
        raise AssertionError('selected product snapshot must not supply replay transaction rules')

    monkeypatch.setattr(selected_fixture, 'StrictFirestore', refuse_selected_fixture)
    corpus = json.loads((backend_tree / 'testing/batch_replay/regressions.json').read_text())
    result = replay(corpus, backend_tree)
    assert result['persisted'] == len(corpus['units'])
    assert not result['exceptions'] and not result['chain_blocks']


def test_invalid_source_slice_is_detected(backend_tree):
    corpus = json.loads((backend_tree / 'testing/batch_replay/regressions.json').read_text())
    corpus['units'] = [corpus['units'][0]]
    corpus['units'][0]['references'][0]['offset_frame'] = 1
    broken = replay(corpus, backend_tree)
    assert (
        broken['exceptions']['source_audio:InvalidRetainedManifest:utils.batch_pipeline.source_audio.materialize'] == 1
    )
    assert compare(broken, {'exceptions': {}, 'unit_issues': {}, 'chain_blocks': []})['regression']


@pytest.mark.parametrize('enabled', ['true', 'false'])
@pytest.mark.parametrize('record_origin', [False, True])
def test_recorded_silence_runs_the_empty_projection_branch(backend_tree, monkeypatch, enabled, record_origin):
    from utils.batch_pipeline.projection import Projector

    monkeypatch.setenv('BATCH_PIPELINE_SILENCE_READ_SKIP_ENABLED', enabled)
    expected = 'ready' if enabled == 'true' and not record_origin else 'persisted'
    original = Projector._assign
    states = []

    def assign(self, sid, *args, **kwargs):
        result = original(self, sid, *args, **kwargs)
        row = self.store.results[sid]
        states.append((row['projection']['state'], row['projection_state']))
        return result

    monkeypatch.setattr(Projector, '_assign', assign)
    corpus = json.loads((backend_tree / 'testing/batch_replay/regressions.json').read_text())
    corpus['units'] = [corpus['units'][-1]]
    corpus['units'][0].update(outcome='silence', spans=[], speech_seconds=0.0, record_origin=record_origin)
    result = replay(corpus, backend_tree)
    assert result['persisted'] == 1 and result['coverage']['followup_exercised'] == 1
    assert states and all(receipt == expected and summary == expected for receipt, summary in states)
    assert not result['exceptions'] and not result['chain_blocks']


@pytest.mark.parametrize(
    'field,value,gap',
    [
        ('outcome', None, 'missing_outcome'),
        ('outcome', 'no_recoverable_speech', 'missing_terminal_empty_evidence'),
        ('lane', 'unknown', 'missing_lane'),
    ],
)
def test_unknown_dispatch_evidence_never_synthesizes_success(backend_tree, field, value, gap):
    corpus = json.loads((backend_tree / 'testing/batch_replay/regressions.json').read_text())
    corpus['units'] = [corpus['units'][-1]]
    corpus['units'][0][field] = value
    result = replay(corpus, backend_tree)
    assert result['persisted'] == 0 and result['coverage'][gap] == 1
    assert result['chain_blocks'][0]['blocked_units'] == 1
