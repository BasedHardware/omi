"""Real loopback metrics, reader, ledger and controller. All identities and operator effects are fixtures."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import count
import json
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import Mock

from prometheus_client import CollectorRegistry, generate_latest
import pytest

from diarizer import batch_pipeline_runtime as runtime
from scripts import phrase_boost_canary as ops, phrase_boost_reader as reader
from scripts.integration_canary_metrics import Refused

START = 100000
IMAGE = 'test@sha256:' + 'a' * 64


def pod(uid='primary', *, trial=False, boosted=False, restart=0):
    name = ops.PB if trial else ops.MAIN
    env = {
        ops.FLAG: str(boosted).lower(),
        'BATCH_PIPELINE_WORKER_PROCESSES': '2',
        'BATCH_PIPELINE_CORRECTNESS_METRICS_ENABLED': 'true',
    }
    if trial:
        env[ops.START] = str(START)
    return {
        'metadata': {
            'uid': uid,
            'namespace': ops.NS,
            'labels': {ops.INSTANCE: name},
            'ownerReferences': [owner('ReplicaSet', name + '-rs')],
        },
        'spec': {
            'nodeSelector': {},
            'containers': [
                {
                    'name': 'worker',
                    'image': IMAGE,
                    'resources': {},
                    'env': [{'name': k, 'value': v} for k, v in env.items()],
                }
            ],
        },
        'status': {
            'phase': 'Running',
            'conditions': [{'type': 'Ready', 'status': 'True'}],
            'containerStatuses': [
                {
                    'name': 'worker',
                    'ready': True,
                    'state': {'running': {}},
                    'containerID': f'worker-{restart}',
                    'restartCount': restart,
                }
            ],
        },
    }


def owner(kind, name):
    return {'controller': True, 'kind': kind, 'name': name, 'uid': name + '-uid'}


def proof(target, request, now, serial='single'):
    name = target['metadata']['labels'][ops.INSTANCE]
    deployment = {'metadata': dict(owner('Deployment', name), namespace=ops.NS)}
    rs = {
        'metadata': dict(
            owner('ReplicaSet', name + '-rs'), namespace=ops.NS, ownerReferences=[owner('Deployment', name)]
        )
    }
    grant = reader.Grant(serial, request, now, now + 30, now, now + 60, name + '-uid', IMAGE)
    return reader.Evidence(
        'urn:omi:control:pb:' + request.phase,
        'urn:omi:prod-omi-gke:prod-omi-backend:pb-metrics:' + request.target[0],
        grant,
        target,
        rs,
        deployment,
    )


def pump(i, n=0, boosted=False, age=1):
    label = f'worker_process="{i}"'
    return f'''omi_batch_worker_loop_age_seconds{{{label}}} {age}
omi_batch_asr_phrase_boost_active{{{label}}} {int(boosted)}
omi_batch_asr_phrase_boost_reallocations_total{{{label}}} 0
omi_batch_asr_phrase_boost_owner_mismatches_total{{{label}}} 0
omi_batch_pipeline_phrase_boost_requests_total{{{label}}} 0
omi_batch_pipeline_correctness_transitions_total{{{label},source="gpu_worker",event="empty_asr_attempt"}} 0
omi_batch_asr_windows_total{{{label},stage="primary",timing="cuda",outcome="words"}} {n}
omi_batch_asr_gpu_seconds_total{{{label},stage="primary",outcome="words"}} {n}
omi_batch_asr_audio_seconds_total{{{label},stage="primary"}} {n*10}
unrelated_total{{private="never_return"}} 1
'''


@pytest.fixture
def loopback():
    state = SimpleNamespace(calls=[], body=pump(0, 2) + pump(1), status=200, on_get=lambda: None)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state.calls.append((self.command, self.path, self.headers['Host']))
            state.on_get()
            raw = state.body.encode()
            self.send_response(state.status)
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    # Bind first so the real reader can never hit an unrelated process.
    with HTTPServer(('127.0.0.1', 8080), Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield state
        finally:
            httpd.shutdown()
            thread.join()


@pytest.fixture
def harness(monkeypatch, tmp_path):
    now = START + 10
    clock = SimpleNamespace(time=lambda: now, monotonic=lambda: now, sleep=lambda _: None)
    monkeypatch.setattr(ops, 'time', clock)
    monkeypatch.setattr(reader, 'time', clock)
    monkeypatch.setattr(ops, 'run', Mock(side_effect=AssertionError('external command')))
    monkeypatch.setattr(ops, 'server', Mock(side_effect=AssertionError('GMP')))
    path = tmp_path / 'claims.sqlite'
    ledger = reader.Ledger(path)
    ledger.provision()
    target = pod()
    request = reader.Request('qualify', reader.incarnation(target), False)
    state = SimpleNamespace(
        path=path, ledger=ledger, clock=clock, target=target, request=request, evidence=proof(target, request, now)
    )
    state.reader = reader.Reader(lambda _: state.evidence, ledger)
    monkeypatch.setattr(ops, 'private_read', state.reader.read)
    return state


def test_real_pump_gauge_measures_tick_age_at_exposition(monkeypatch):
    monkeypatch.setattr(runtime, 'python_scheduler_enabled', lambda: False)
    state = runtime.RuntimeState()
    registry = CollectorRegistry()
    server = runtime.health_server(state, registry, 0, '127.0.0.1')
    try:
        first = registry.get_sample_value(reader.AGE)
        state.ticked_at -= 61
        assert registry.get_sample_value(reader.AGE) >= first + 61
        page = generate_latest(registry)
        merged = runtime.merge_metrics([(0, page), (1, page)]).decode()
        assert min(reader._ages(merged)) >= 61
    finally:
        server.shutdown()
        server.server_close()


def test_no_live_client_or_proxy(monkeypatch):
    command = Mock()
    monkeypatch.setattr(ops, 'run', command)
    with pytest.raises(Refused, match='private_reader_disabled'):
        ops.scrape(pod(), False)
    command.assert_not_called()


def test_only_aggregate_results_and_single_use_across_restart(harness, loopback):
    result = ops.scrape(harness.target, False)
    assert result == Counter(windows=2, gpu_seconds=2, audio_seconds=20)
    assert set(result) == {'windows', 'gpu_seconds', 'audio_seconds', 'empty', 'requests'}
    restarted = reader.Reader(lambda _: harness.evidence, reader.Ledger(harness.path))
    with pytest.raises(Refused, match='ledger'):
        restarted.read(harness.request)
    harness.evidence = replace(harness.evidence, grant=replace(harness.evidence.grant, request_id='another'))
    with pytest.raises(Refused, match='ledger'):
        restarted.read(harness.request)
    assert loopback.calls == [('GET', '/metrics', '127.0.0.1:8080')]


def test_wrong_route_and_identity_denied_before_io(harness, loopback):
    for route in [
        dict(method='POST'),
        dict(path='/ready'),
        dict(path='/metrics?q=1'),
        dict(body=b'x'),
        dict(forwarded=True),
    ]:
        with pytest.raises(Refused):
            harness.reader.read(harness.request, **route)
    good = harness.evidence
    for bad in (
        replace(good, peer_uri='shared'),
        replace(good, server_uri='other'),
        replace(good, pod=pod('other')),
        replace(good, pod=pod(restart=1)),
        replace(good, grant=replace(good.grant, deployment_uid='other')),
        replace(good, grant=replace(good.grant, image='other')),
        replace(good, replica_set={'metadata': dict(good.replica_set['metadata'], uid='other')}),
    ):
        harness.evidence = bad
        with pytest.raises(Refused):
            harness.reader.read(harness.request)
    harness.evidence = good
    harness.path.unlink()
    with pytest.raises(Refused, match='ledger'):
        harness.reader.read(harness.request)
    assert not loopback.calls


@pytest.mark.parametrize('failure', ['revoked', 'restart', 'expiry', 'slow'])
def test_recheck_in_flight(harness, loopback, failure):
    def change():
        if failure == 'revoked':
            harness.evidence = None
        elif failure == 'restart':
            harness.evidence = replace(harness.evidence, pod=pod(restart=1))
        elif failure == 'expiry':
            harness.clock.time = lambda: START + 70
        else:
            harness.clock.monotonic = lambda: START + 15

    loopback.on_get = change
    with pytest.raises(Refused):
        ops.scrape(harness.target, False)
    assert len(loopback.calls) == 1


@pytest.mark.parametrize('fault', ['partial', 'duplicate', 'missing', 'stale', 'nan', 'marker', 'redirect', 'bias'])
def test_fail_closed_on_bad_scrape(harness, loopback, fault):
    loopback.body = {
        'partial': pump(0),
        'duplicate': pump(0) + pump(1) + pump(1),
        'missing': pump(0) + pump(1).replace(reader.AGE, 'absent'),
        'stale': pump(0) + pump(1, age=60),
        'nan': pump(0) + pump(1, age='NaN'),
        'marker': pump(0) + pump(1).replace('owner_mismatches_total', 'missing'),
        'bias': pump(0) + pump(1, boosted=True),
    }.get(fault, loopback.body)
    if fault == 'redirect':
        loopback.status = 302
    with pytest.raises(Refused):
        ops.scrape(harness.target, False)
    assert len(loopback.calls) == 1


class ControlPlane:
    """Model kubectl reads and record the actual rollback/cleanup command sequence."""

    def __init__(self, phase, inventory):
        self.inventory = inventory
        self.cleanup = phase == 'cleanup'
        self.parked = self.cleanup
        self.events = []

    def hpa(self):
        suffix = '' if self.cleanup else '_minus_one'
        metrics = [
            {
                'external': {
                    'metric': {'name': m['name']['as'] + suffix},
                    'target': {'type': 'AverageValue', 'averageValue': f'{target}m'},
                }
            }
            for m, target in ops.CANARY_TARGETS
        ]
        return {
            'metadata': {'resourceVersion': '1'},
            'spec': {
                'scaleTargetRef': {'name': ops.MAIN},
                'metrics': metrics,
                'minReplicas': 3 if self.cleanup else 2,
                'maxReplicas': 12 if self.cleanup else 11,
            },
            'status': {'currentMetrics': metrics},
        }

    def command(self, verb, resource, *args, **kwargs):
        if verb == 'get':
            if resource == 'hpa':
                return json.dumps(self.hpa())
            name = args[1].split('=')[1] if resource == 'pods' else args[0]
            targets = [p for p in self.inventory.values() if p['metadata']['labels'][ops.INSTANCE] == name]
            replicas = 0 if name == ops.PB and self.parked else len(targets)
            if resource == 'pods':
                return json.dumps({'items': targets[:replicas]})
            assert resource == 'deployment'
            return json.dumps(
                {
                    'spec': {
                        'replicas': replicas,
                        'template': targets[0] if targets else {},
                        'strategy': {'rollingUpdate': {'maxSurge': 0}},
                    }
                }
            )
        if (verb, resource) == ('patch', 'deployment'):
            assert args[0] == ops.PB and json.loads(args[-1])['spec']['replicas'] == 0
            self.parked = True
            self.events.append('park')
        elif verb == 'scale':
            assert self.parked and args[0] == ops.PB
            self.parked = False
            self.events.append('restart')
        elif (verb, resource) == ('patch', 'hpa'):
            assert self.parked and json.loads(args[-1])['spec']['maxReplicas'] == 12
            self.events.append('restore')
        elif verb == 'delete':
            assert self.cleanup and resource == 'deployment/' + ops.PB
            self.events.append('delete')
        else:
            assert verb == 'rollout' and resource == 'status'


def bind_phase(harness, monkeypatch, phase, inventory):
    cluster = ControlPlane(phase, inventory)
    monkeypatch.setattr(ops, 'kubectl', cluster.command)
    monkeypatch.setattr(ops, 'active_rule', lambda: {'active': cluster.cleanup, 'rollout_percentage': 100})
    serials = count()

    def send(request):
        assert request.phase == phase
        target = inventory[request.target[0]]
        evidence = proof(target, request, harness.clock.time(), str(next(serials)))
        return reader.Reader(lambda _: evidence, harness.ledger).read(request)

    monkeypatch.setattr(ops, 'private_read', send)
    return cluster


def test_watch_rebaseline_same_uid_and_stop_restarted_trial(harness, loopback, monkeypatch):
    primary = pod()
    trial = pod('trial', trial=True, boosted=True)
    inventory = {'primary': primary, 'trial': trial}
    bind_phase(harness, monkeypatch, 'watch', inventory)
    frames = iter([(0, 1), (0, 3), (1, 700), (1, 705)])
    deltas = []

    # Serialize the two synthetic pods sharing the single loopback fixture.
    send = ops.private_read
    lock = threading.Lock()
    step = SimpleNamespace(windows=0)

    def transport(request):
        with lock:
            loopback.body = pump(0, step.windows, request.boosted) + pump(1, 0, request.boosted)
            return send(request)

    def advance(_):
        restart, step.windows = next(frames)
        inventory['primary'] = pod(restart=restart)

    monkeypatch.setattr(ops, 'private_read', transport)
    advance(0)
    harness.clock.sleep = advance

    def decide(elapsed, trial, control, loads, **kwargs):
        deltas.append(control['windows'])
        return 'clean' if len(deltas) == 3 else 'sampling'

    monkeypatch.setattr(ops, 'decision', decide)
    monkeypatch.setattr(ops, 'admission_time', lambda ready: START + 1)
    monkeypatch.setattr(ops, 'server', lambda elapsed: {})
    assert ops.observe(START) == 'clean'
    assert deltas == [2, 2, 7]
    inventory['trial'] = pod('trial', trial=True, boosted=True, restart=1)
    with pytest.raises(Refused, match='incarnation_changed'):
        ops.scrape(inventory['trial'], True, phase='watch', start=START)
    assert len(loopback.calls) == 8


@pytest.mark.parametrize('case', ['cutoff', 'loss', 'restart', 'partial', 'no_progress'])
def test_independent_rollback_requires_fresh_unboosted_work(harness, loopback, monkeypatch, case):
    inventory = {'fresh': pod('fresh', trial=True)}
    cluster = bind_phase(harness, monkeypatch, 'rollback', inventory)
    # The watch grant is revoked or its absolute window has ended. Rollback
    # must not depend on the watcher or its approval still being present.
    previous = pod('old', trial=True, boosted=True)
    req = reader.Request('watch', reader.incarnation(previous), True, START)
    harness.evidence = proof(previous, req, harness.clock.time())
    loopback.body = pump(0, boosted=True) + pump(1, boosted=True)
    harness.reader.read(req)
    if case == 'cutoff':
        harness.clock.time = lambda: START + 14400
    else:
        harness.evidence = None
    with pytest.raises(Refused):
        harness.reader.read(req)
    loopback.body = pump(0, 2) + pump(1)

    def tick(_):
        if case == 'restart':
            inventory['fresh'] = pod('fresh', trial=True, restart=1)
        if case != 'no_progress':
            loopback.body = pump(0, 4) + ('' if case == 'partial' else pump(1))

    harness.clock.sleep = tick
    if case in ('loss', 'cutoff'):
        ops.execute('rollback', 0, 0)
        assert cluster.events == ['park', 'restart', 'park', 'restore']
        assert len(loopback.calls) == 3
    else:
        with pytest.raises(Refused):
            ops.execute('rollback', 0, 0)
        assert cluster.events == ['park', 'restart', 'park']


def test_cleanup_separate_approval_checks_every_primary(harness, loopback, monkeypatch):
    inventory = {str(i): pod(str(i), boosted=True) for i in range(3)}
    cluster = bind_phase(harness, monkeypatch, 'cleanup', inventory)
    loopback.body = pump(0, boosted=True) + pump(1, boosted=True)
    with pytest.raises(Refused, match='hold_two_hours'):
        ops.execute('cleanup', START, 0)
    assert not loopback.calls
    inventory['2']['metadata']['deletionTimestamp'] = 'terminating'
    with pytest.raises(Refused):
        ops.execute('cleanup', START - 7200, 0)
    assert not cluster.events
    inventory['2']['metadata'].pop('deletionTimestamp')
    calls = len(loopback.calls)
    ops.execute('cleanup', START - 7200, 0)
    assert len(loopback.calls) - calls == 3
    assert cluster.events == ['delete']


# Design fixture only. Neither the CLI nor reader.Ledger implements this coordinator.
# Open a new connection on every transition so no winner or revocation lives in memory.
class StopModel:
    def __init__(self, path):
        self.path = path

    def change(self, sql, *args):
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True)) as db, db:
            return db.execute(sql, args).rowcount == 1

    def state(self):
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True)) as db:
            db.row_factory = sqlite3.Row
            return db.execute('SELECT * FROM stop WHERE epoch=?', (START,)).fetchone()

    def authorize(self):
        self.change('''CREATE TABLE stop (epoch INTEGER PRIMARY KEY, winner TEXT, step TEXT, deadline INTEGER,
                                  revoked INTEGER DEFAULT 0, alert INTEGER DEFAULT 0)''')
        self.change("INSERT INTO stop(epoch, step) VALUES (?, 'armed')", START)

    def signal(self, source, now, *, lost=False, epoch=START):
        # The supervisor supplies trusted time and liveness. No target or grant input.
        cutoff = START + ops.CAP
        if (source == 'loss' and not lost) or (source == 'cutoff' and now < cutoff):
            return False
        if source not in ('loss', 'cutoff', 'watch') or now < START:
            return False
        deadline = min(now, cutoff) + reader.PHASE_SECONDS['rollback']
        return now < deadline and self.change(
            """UPDATE stop SET winner=?, step='claimed', deadline=?
               WHERE epoch=? AND step='armed'""",
            source,
            deadline,
            epoch,
        )

    def move(self, expected, next_step):
        return self.change('UPDATE stop SET step=? WHERE epoch=? AND step=?', next_step, START, expected)

    def reserve_write(self, expected, pending, now):
        if not self.change(
            'UPDATE stop SET step=? WHERE epoch=? AND step=? AND revoked=0 AND deadline>?',
            pending,
            START,
            expected,
            now,
        ):
            raise Refused('write_denied')

    def revoke_reads(self):
        self.change('UPDATE stop SET revoked=1 WHERE epoch=?', START)

    def alert(self, expected):
        return self.change("UPDATE stop SET step='held', alert=1 WHERE epoch=? AND step=?", START, expected)


@pytest.fixture
def backstop(harness, monkeypatch):
    model = StopModel(harness.path)
    model.authorize()
    now = START + ops.CAP
    harness.clock.time = lambda: now
    inventory = {'replacement': pod('replacement', trial=True)}
    cluster = ControlPlane('rollback', inventory)

    def rule(verb, key, *args):
        assert key == ops.RULE
        if verb == 'show':
            return json.dumps({'active': 'deactivate' not in cluster.events})
        assert verb == 'set' and '--inactive' in args
        cluster.events.append('deactivate')

    monkeypatch.setattr(ops, 'rule', rule)
    monkeypatch.setattr(ops, 'kubectl', cluster.command)
    samples = count(1)
    monkeypatch.setattr(reader, '_page', lambda: pump(0, next(samples)) + pump(1))

    # Independent issuer fixture. Only the executor can request evidence. Inventory
    # and scope come from the fixture, never the trigger or the requested pod.
    serials = count()

    def issue(caller, request):
        state = model.state()
        target = inventory['replacement']
        if (
            caller != 'executor'
            or cluster.parked
            or state['step'] != 'verifying'
            or state['revoked']
            or harness.clock.time() >= state['deadline']
            or request != reader.Request('rollback', reader.incarnation(target), False, START)
        ):
            return None
        evidence = proof(target, request, harness.clock.time(), str(next(serials)))
        grant = replace(
            evidence.grant,
            expires=min(state['deadline'], evidence.grant.expires),
            phase_open=state['deadline'] - reader.PHASE_SECONDS['rollback'],
            phase_end=state['deadline'],
        )
        return replace(evidence, grant=grant)

    def read(request):
        evidence = issue('executor', request)

        def attest(_):
            state = model.state()
            return evidence if state['step'] == 'verifying' and not state['revoked'] else None

        return reader.Reader(attest, reader.Ledger(harness.path)).read(request)

    monkeypatch.setattr(ops, 'private_read', read)
    return SimpleNamespace(model=model, cluster=cluster, issue=issue, clock=harness.clock, path=harness.path)


class LostExecutor(Exception):
    pass


def run_claim(backstop, monkeypatch, *, crash=None):
    """Run the real controller behind a simulated writer that journals the restart first."""
    model = StopModel(backstop.path)
    cluster = backstop.cluster
    if not model.move('claimed', 'draining'):
        return False

    def writer(verb, resource, *args, **kwargs):
        # Simulate process death: even Python finally cannot reach the writer again.
        if model.state()['step'] == 'restart_pending':
            raise LostExecutor
        # rollback() calls park() again in finally even when scale was denied.
        # The fake writer can prove the first park still holds with no intervening scale.
        if (verb, resource) == ('patch', 'deployment') and cluster.parked and model.state()['step'] == 'draining':
            return
        if verb == 'scale':
            assert cluster.parked
            model.reserve_write('draining', 'restart_pending', backstop.clock.time())
            if crash != 'before_commit':
                cluster.command(verb, resource, *args, **kwargs)
            if crash:
                raise LostExecutor
            assert model.move('restart_pending', 'verifying')
            return
        if (verb, resource) == ('patch', 'hpa'):
            model.reserve_write('verifying', 'restore_pending', backstop.clock.time())
        return cluster.command(verb, resource, *args, **kwargs)

    monkeypatch.setattr(ops, 'kubectl', writer)
    try:
        ops.execute('rollback', 0, 0)
    except Refused:
        assert model.alert(model.state()['step'])
        raise
    assert model.move('restore_pending', 'done')
    return True


@pytest.mark.parametrize('sources', [('loss', 'cutoff'), ('loss', 'cutoff', 'watch')])
def test_concurrent_stops_and_replays_execute_one_rollback(backstop, monkeypatch, sources):
    barrier = threading.Barrier(len(sources))

    def deliver(source):
        supervisor = StopModel(backstop.path)
        barrier.wait(timeout=5)
        return supervisor.signal(source, backstop.clock.time(), lost=True)

    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        results = list(pool.map(deliver, sources))
    assert results.count(True) == 1
    restarted = StopModel(backstop.path)
    assert restarted.state()['winner'] == sources[results.index(True)]
    assert not restarted.signal('loss', backstop.clock.time(), lost=True)
    assert run_claim(backstop, monkeypatch)
    assert restarted.state()['step'] == 'done'
    for source in sources:
        assert not restarted.signal(source, backstop.clock.time(), lost=True)
    assert not run_claim(backstop, monkeypatch)
    assert backstop.cluster.events == ['deactivate', 'park', 'restart', 'park', 'restore']


def test_revocation_survives_restart_without_disabling_emergency_park(backstop, monkeypatch):
    backstop.model.revoke_reads()
    assert StopModel(backstop.path).signal('cutoff', backstop.clock.time())
    with pytest.raises(Refused, match='write_denied'):
        run_claim(backstop, monkeypatch)
    assert backstop.model.state()['alert']
    assert backstop.cluster.parked and backstop.cluster.events == ['deactivate', 'park']


def test_revocation_after_good_samples_blocks_restore(backstop, monkeypatch):
    assert backstop.model.signal('cutoff', backstop.clock.time())
    command = backstop.cluster.command

    def revoke_on_final_park(*args, **kwargs):
        result = command(*args, **kwargs)
        if args[:2] == ('patch', 'deployment') and 'restart' in backstop.cluster.events:
            StopModel(backstop.path).revoke_reads()
        return result

    monkeypatch.setattr(backstop.cluster, 'command', revoke_on_final_park)
    with pytest.raises(Refused, match='write_denied'):
        run_claim(backstop, monkeypatch)
    assert backstop.model.state()['alert']
    assert backstop.cluster.events == ['deactivate', 'park', 'restart', 'park']


def test_only_preapproved_run_and_executor_get_replacement_reads(backstop):
    model = backstop.model
    request = reader.Request('rollback', reader.incarnation(pod('replacement', trial=True)), False, START)
    assert not model.signal('loss', START + 10)
    assert not model.signal('cutoff', START + ops.CAP - 1)
    assert not model.signal('loss', START + 10, lost=True, epoch=START - 1)
    assert model.signal('cutoff', START + ops.CAP)
    assert backstop.issue('executor', request) is None
    assert model.move('claimed', 'verifying')
    for caller in ('loss', 'cutoff', 'watch'):
        assert backstop.issue(caller, request) is None
    assert backstop.issue('executor', replace(request, start=START - 1)) is None
    assert backstop.issue('executor', replace(request, target=('other', 'worker-0', 0))) is None
    assert backstop.issue('executor', request) is not None
    model.revoke_reads()
    assert backstop.issue('executor', request) is None


@pytest.mark.parametrize('fault', ['revoked', 'expired'])
def test_loss_then_authority_ends_during_verification(backstop, monkeypatch, fault):
    model = backstop.model
    backstop.clock.time = lambda: START + 10
    assert model.signal('loss', backstop.clock.time(), lost=True)

    def interrupt(_):
        if fault == 'revoked':
            StopModel(backstop.path).revoke_reads()
        else:
            backstop.clock.time = lambda: START + 10 + 5400

    backstop.clock.sleep = interrupt
    with pytest.raises(Refused, match='access_unavailable'):
        run_claim(backstop, monkeypatch)
    assert model.state()['alert']
    assert not model.signal('cutoff', START + ops.CAP)
    assert backstop.cluster.parked and backstop.cluster.events == ['deactivate', 'park', 'restart', 'park']


@pytest.mark.parametrize('crash', ['before_commit', 'after_commit'])
def test_lost_restart_ack_never_reissues_scale_or_restores(backstop, monkeypatch, crash):
    assert backstop.model.signal('cutoff', backstop.clock.time())
    with pytest.raises(LostExecutor):
        run_claim(backstop, monkeypatch, crash=crash)

    # A new supervisor reads the remote state. It may only compensate, never
    # replay the unknown write or infer fresh unboosted evidence from a replica.
    def recover():
        model = StopModel(backstop.path)
        if model.alert('restart_pending'):
            monkeypatch.setattr(ops, 'kubectl', backstop.cluster.command)
            if ops.deployment(ops.PB)['replicas'] or ops.pods(ops.PB):
                ops.park()

    assert backstop.model.state()['step'] == 'restart_pending'
    assert not StopModel(backstop.path).signal('loss', backstop.clock.time(), lost=True)
    recover()
    recover()
    assert backstop.model.state()['alert']
    assert not run_claim(backstop, monkeypatch)
    expected = ['park', 'restart', 'park'] if crash == 'after_commit' else ['park']
    assert backstop.cluster.parked and backstop.cluster.events == ['deactivate', *expected]
