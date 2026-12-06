from pathlib import Path
import sys

import pytest

from testing.batch_replay.driver.candidate import run_candidate
from testing.batch_replay.driver.compare import aa_differences, firestore_budget_overages
from testing.batch_replay.driver.main import cases_for
from testing.batch_replay.emit.records import Emitter, decision


def test_smoke_tier_pins():
    assert len(cases_for('S')) >= 12


def test_firestore_budget_compares_shared_inputs_and_requires_counts():
    python = {
        'kind': 'counting_simulator',
        'stages': {
            'admission': {'reads': 10, 'writes': 0},
            'commit': {'reads': 10, 'writes': 0},
            'harness': {'reads': 100, 'writes': 100},
        },
    }
    assert firestore_budget_overages(python, {'firestore': {'reads': 21, 'writes': 0}}) == []
    assert firestore_budget_overages(python, {'firestore': {'reads': 22, 'writes': 1}}) == ['reads', 'writes']
    with pytest.raises(KeyError, match='writes'):
        firestore_budget_overages(python, {'firestore': {'reads': 0}})
    with pytest.raises(ValueError, match='invalid Firestore count'):
        firestore_budget_overages(python, {'firestore': {'reads': -1, 'writes': 0}})


def test_aa_compares_strict_payload_and_checks_lease_binding():
    def sample(lease, speech='1.000'):
        emitter = Emitter('synthetic', '0' * 40, '1' * 64, lambda: 0)
        emitter.publish(
            [
                decision('lease', 'unit', 'unit', 'owner', 'leased', issued={'lease': lease}),
                decision(
                    'complete',
                    'unit',
                    'unit',
                    'owner',
                    'result_ready',
                    issued={'lease': lease},
                    shared={'measured_s': speech},
                ),
            ]
        )
        return emitter.records

    first, second = sample('one'), sample(19)
    assert aa_differences(first, second) == 0
    assert aa_differences(first, sample(19, speech='1.001')) == 1
    second[-1]['issued']['lease'] = 20
    with pytest.raises(ValueError, match='invalid_token_binding'):
        aa_differences(first, second)


@pytest.mark.skipif(not Path('/usr/bin/sandbox-exec').exists(), reason='requires sandbox-exec')
def test_loopback_candidate_transport(tmp_path):
    candidate = tmp_path / 'candidate'
    candidate.write_text(f'#!{sys.executable}\n' + '''
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json

class Handler(BaseHTTPRequestHandler):
    step = -1

    def reply(self, payload):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        assert self.path == '/replay/v1/step'
        value = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if value['step']['do'] != 'init':
            Handler.step += 1
        self.reply(b'{}')

    def do_GET(self):
        if self.path == '/replay/v1/checkpoint':
            self.reply(json.dumps({'step': Handler.step, 'records': 1}).encode())
        else:
            assert self.path == '/replay/v1/records'
            self.reply(b'{}\\n')

parser = argparse.ArgumentParser()
parser.add_argument('--listen', choices=['127.0.0.1:0'])
parser.parse_args()
server = HTTPServer(('127.0.0.1', 0), Handler)
print(json.dumps({'port': server.server_port}), flush=True)
server.serve_forever()
''')
    candidate.chmod(0o700)
    records, checkpoints = run_candidate(candidate, tmp_path, {'script': [{'do': 'checkpoint'}]})
    assert records == b'{}\n'
    assert checkpoints == [{'step': 0, 'records': 1}, {'step': 1, 'records': 1}]


def test_replay_distinguishes_local_gpu_admissions_from_paid_stt():
    from testing.batch_replay.emit.records import compute_operation

    assert compute_operation('parakeet', False) == 'gpu_admit'
    assert compute_operation('parakeet', True) is None
    assert compute_operation('byok', False) == 'stt_submit'
    assert compute_operation('byok', True) == 'stt_recover'


@pytest.mark.parametrize(
    'suffix,boundary,expected',
    [
        ('b11-same-completion-replayed', 'complete', 'replay_same'),
        ('b11-changed-completion-refused', 'complete', 'refused_stale'),
        ('b10-heartbeat-before-expiry', 'lease', 'renewed'),
        ('b22-poll-through-publication', 'status_view', 'completed'),
        ('b22-foreign-and-deleted-poll', 'status_view', 'unavailable'),
        ('b04-invalid-duration-and-untrusted-target', 'intake', 'refused_422'),
    ],
)
def test_contract_step_drives_reference_boundary(suffix, boundary, expected):
    import testing.pipeline_sim  # Initializes synthetic provider defaults.

    from testing.batch_replay.driver.python_side import PythonReplay
    from testing.batch_replay.driver.scripted import case_limitation

    case = next(case for case in cases_for('C') if case['name'] == f'c-{suffix}')
    assert case_limitation(case) is None
    replay = PythonReplay(case, '0' * 40, 11, 0, 1).run()
    assert any(
        record['key']['boundary'] == boundary and record['disposition'] == expected for record in replay.emitter.records
    )
