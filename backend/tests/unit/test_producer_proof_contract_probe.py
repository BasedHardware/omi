"""The exact-image producer-proof probe (custody rev 5): release and hold both pinned, offline."""

import importlib.util
from pathlib import Path
import socket
import sys
import time
from unittest.mock import patch

import pytest
import yaml

from tests.unit.test_batch_pipeline_chart import by_name, render_prod
from utils.batch_pipeline import record_producer_proof as proof_module
from utils.batch_pipeline import record_seal_sweeper as sweeper_module

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / 'backend'
TOOLS = ROOT / '.github/scripts'
FIXTURES = Path(__file__).resolve().parent / 'fixtures'


def _load(name, path):
    with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


probe = _load('producer_proof_contract_probe', TOOLS / 'producer_proof_contract_probe.py')
admission = _load('admit_producer_proof', TOOLS / 'admit_producer_proof.py')

RELEASE = ('R1', 'R2', 'R3', 'R4', 'R5')
HOLD = ('H1', 'H2', 'H3', 'H4', 'H5', 'H7', 'H8', 'H9', 'H10')


@pytest.fixture(autouse=True)
def _lease_off(monkeypatch):
    # run_probe pins the mode itself; monkeypatch restores the process env afterwards.
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'off')
    monkeypatch.setenv('ENCRYPTION_SECRET', 'producer-proof-probe-test-key-0000000')
    monkeypatch.delenv('RECORD_PRODUCER_PROOF_COVERAGE', raising=False)


_STATIC = []


@pytest.fixture(autouse=True)
def _cached_static(monkeypatch, request):
    # The whole-tree scan costs ~0.7 s; only its own test pays for it. The rest reuse one result.
    if 'static_scan' in request.node.name:
        return  # These tests exercise the scanner itself.
    if not _STATIC:
        _STATIC.append(probe.check_static(BACKEND))
    monkeypatch.setattr(probe, 'check_static', lambda root: _STATIC[0])


def _run(**modules):
    return probe.run_probe(BACKEND, **modules)


def test_probe_static_scan_passes_on_current_tree():
    assert probe.check_static(BACKEND) == (
        {'repair_uses_dual_reader': True, 'proof_callers_enumerated': True, 'only_predicate_reads_pods': True},
        [],
    )


def _mismatched(result):
    return {problem.split(':')[1] for problem in admission.compare(result) if problem.startswith('case')}


def test_probe_matches_expected_table_on_current_tree():
    result = _run()
    assert admission.compare(result) == []
    assert result['contract'] == proof_module.PRODUCER_PROOF_CONTRACT == 2
    assert result['findings'] == [] and result['errors'] == {}


@pytest.mark.parametrize('rollback', [False, True])
def test_production_seal_jobs_query_the_configured_populations(tmp_path, rollback):
    overrides = ['--set-string', 'recordProducerProof.coverage=pusher'] if rollback else []
    result = render_prod(*overrides)
    assert result.returncode == 0, result.stderr
    jobs = by_name(yaml.safe_load_all(result.stdout), 'CronJob')
    started = time.time() - 600
    items = [probe._pod('pusher-live', 'pusher', started)]
    if not rollback:
        items.append(probe._pod('pushd-live', 'pushd', started))
    selector = 'app.kubernetes.io/name=pusher' if rollback else 'app.kubernetes.io/name in (pusher,pushd)'
    for role in ('repair', 'sweeper'):
        spec = jobs[f'record-seal-{role}']['spec']['jobTemplate']['spec']['template']['spec']
        env = next(c['env'] for c in spec['containers'] if c['name'] == role)
        [coverage] = [e['value'] for e in env if e['name'] == 'RECORD_PRODUCER_PROOF_COVERAGE']
        assert coverage == ('pusher' if rollback else 'pusher,pushd')
        reader = probe.Harness(proof_module, sweeper_module, tmp_path)
        proof = reader.read(items, coverage=coverage)
        assert [probe._selector(url) for url in reader.urls] == [('/api/v1/namespaces/prod-omi-backend/pods', selector)]
        assert set(proof['pods']) == {item['metadata']['name'] for item in items}
        assert proof['pushd_pods'] == (0 if rollback else 1)
        assert not reader.dead({'p': probe._token('pusher-live', started, engine='pusher')}, proof)
        assert not reader.dead({'d': probe._token('pushd-live', started)}, proof)
        assert reader.dead({'d': probe._token('pushd-gone', started)}, proof) == (not rollback)


def test_probe_fails_always_held_fixture(monkeypatch):
    monkeypatch.setattr(proof_module, 'producer_tokens_dead', lambda *args, **kwargs: False)
    assert _mismatched(_run()) == set(RELEASE)


def test_probe_fails_always_dead_fixture(monkeypatch):
    monkeypatch.setattr(proof_module, 'producer_tokens_dead', lambda *args, **kwargs: True)
    assert _mismatched(_run()) == set(HOLD)


def test_probe_fails_pusher_only_reader_fixture(monkeypatch):
    # The reader ignores the coverage key and keeps today's pusher-only LIST.
    monkeypatch.setattr(sweeper_module, 'producer_proof_coverage', lambda: proof_module.DEFAULT_COVERAGE)
    result = _run()
    assert result['static']['dual_selector'] is False
    assert {'R1', 'R2', 'R4'} <= _mismatched(result)


def test_probe_fails_pre_c0_fixture():
    legacy = _load('record_producer_proof_pre_c0', FIXTURES / 'record_producer_proof_pre_c0.py')
    result = _run(proof=legacy)
    problems = admission.compare(result)
    assert result['contract'] is None and any(p.startswith('contract:') for p in problems)
    # The hazard: pre-C0 judges a live pushd token dead by its absence from a pusher-only proof.
    assert {'H2', 'H3', 'H4'} <= _mismatched(result)


def test_probe_fails_partial_revert_fixture(tmp_path):
    # Contract constant kept, coverage check removed: absence from any proof kills a pushd token.
    source = (BACKEND / probe.PROOF_PATH).read_text()
    guard = "        if engine not in proof_coverage(proof):\n            return False"
    assert guard in source
    path = tmp_path / 'record_producer_proof_partial.py'
    path.write_text(source.replace(guard, '        pass'))
    partial = _load('record_producer_proof_partial', path)
    result = _run(proof=partial)
    assert result['contract'] == 2
    assert {'H3', 'H4'} <= _mismatched(result)


def test_probe_static_scan_flags_repair_callsite_on_pusher_reader(tmp_path):
    repair = tmp_path / 'utils/batch_pipeline/record_seal_cluster_repair.py'
    repair.parent.mkdir(parents=True)
    repair.write_text(
        'from utils.batch_pipeline.record_seal_sweeper import read_pusher_pod_proof\nread_pusher_pod_proof()\n'
    )
    static, findings = probe.check_static(tmp_path)
    assert static['repair_uses_dual_reader'] is False
    assert 'repair_reader:utils/batch_pipeline/record_seal_cluster_repair.py:read_pusher_pod_proof' in findings


def test_probe_static_scan_flags_new_proof_consumer(tmp_path):
    stray = tmp_path / 'utils/other/new_consumer.py'
    stray.parent.mkdir(parents=True)
    stray.write_text("def judge(proof):\n    return load_pusher_pod_proof('x', 'y'), proof['pods']\n")
    static, findings = probe.check_static(tmp_path)
    assert static['proof_callers_enumerated'] is False and static['only_predicate_reads_pods'] is False
    assert 'unlisted_caller:utils/other/new_consumer.py' in findings


def test_probe_runs_offline(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('the probe must not open a network connection')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    assert admission.compare(_run()) == []
