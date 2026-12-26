import asyncio
import json
import time
from pathlib import Path
from dataclasses import replace
from unittest.mock import Mock

import pytest

from tests.unit.test_batch_pipeline_quarantine_recovery import setup
from tests.unit.test_batch_service_recovery import batch, NOW
from database.batch_pipeline_projection_usage import service_recovery
from tests.unit.test_batch_provider_stt import world


@pytest.mark.parametrize('case', ['lost_sent', 'lost_unsent', 'normal', 'saved'])
def test_provider_loss(batch, world, monkeypatch, case):
    from tests.unit import test_batch_provider_stt as p

    _, store = world
    monkeypatch.setenv('BATCH_VENDOR_FAILOVER_ENABLED', 'true')
    p.admit(monkeypatch, store, [replace(p.item('seg', 10), duration_seconds=40.0)], 'content-p', p.JA)
    artifacts, vendor = p.Artifacts(), p.Vendor()

    def runner(at):
        stage = p.stage(
            store,
            artifacts,
            vendor,
            now=at,
            inspect=lambda *_: (b'\0\0' * 16000 * 40, 40.0, [{'start': 0.0, 'end': 30.0}]),
        )
        stage.armed = lambda: True
        stage.failover_routes = lambda _: ('soniox',)
        return stage

    at = 200.0
    if case == 'lost_unsent':
        runner(at).protocol.start('seg', 'first', at, 'modulate', measured_vad_speech_seconds=30.0)
    elif case in ('lost_sent', 'saved'):
        artifacts.fail_persist = True
        assert runner(at).run('seg').outcome == 'retry'
        artifacts.fail_persist = False
        if case == 'saved':
            token = p.job(store, 'seg')['provider_intent']['token']
            artifacts.results[f'gs://synthetic/results/seg/{token}.enc'] = p.Vendor()(
                None, 'ja', (b'', 40.0, [{'start': 0.0, 'end': 30.0}]), service='modulate'
            )
    if case.startswith('lost'):
        at += p.ABANDON_SECONDS + 2
        replay = runner(at).run('seg')

        assert p.job(store, 'seg')['state'] == p.PENDING
        at = max(at, replay.available_at or at)
    outcome = runner(at + 1).run('seg')
    assert outcome.reason == 'processed', outcome
    e = p.OrderedMerge(store).commit_next(p.OWNER, at + 2)
    assert e
    j = p.job(store, 'seg')
    s, b = batch
    actual = next(iter(artifacts.results.values()))['speech_seconds']
    s.client.rows['batch_pipeline_dev_jobs', 'seg'] = j
    s.client.rows['batch_pipeline_dev_results', 'seg'] = {
        **e,
        'projection': {'state': 'ready', 'speech_seconds': actual, 'persisted_at': at + 3},
    }
    assert s.prepare_accounting(b, NOW)['billing_delta'] == (0 if case.startswith('lost') else 30)


def test_denied_then_lease_loss(batch, monkeypatch):
    from tests.unit.test_batch_allowance_legacy_period import setup_admission, DEC_ENQUEUE as T, admission, Scheduler
    from tests.unit.test_batch_pipeline_scheduler import WorkResult, OrderedMerge

    store, receipt, funded, _, _ = setup_admission(monkeypatch, T)
    assert receipt()['held_reason'] == {'segment': 'allowance_exhausted'}
    assert store.rows['jobs', 'segment']['allowance_waited'] is True
    q = Scheduler(store)
    assert q.recover(T + 181) == 1 and q.recover(T + 186) == 1
    lease = q.pull(T + 187)[0]
    funded.return_value = (True, 'entitled')
    assert asyncio.run(admission.authorize(store, [{'segment_id': 'segment', 'token': lease.token}], now=T + 188))[
        'allowed'
    ] == ['segment']
    assert q.complete(WorkResult('segment', 'gs://test/seg'), lease.token, T + 189)
    j = store.rows['jobs', 'segment']
    e = OrderedMerge(store).commit_next(j['owner_id'], T + 190)
    assert e
    s, b = batch
    b = replace(b, segment_ids=('segment',))
    s.client.rows['batch_pipeline_dev_jobs', 'segment'] = j
    s.client.rows['batch_pipeline_dev_results', 'segment'] = {
        **e,
        'projection': {'state': 'ready', 'speech_seconds': 30, 'persisted_at': T + 191},
    }
    assert s.prepare_accounting(b, NOW)['billing_delta'] == 30


@pytest.mark.asyncio
@pytest.mark.parametrize('abort', ['fatal', 'shutdown', 'normal'])
async def test_real_pump(batch, abort):
    from tests.unit import test_batch_pipeline_pump as p

    class Poisoned:
        def process_batch(self, items):
            raise p.FatalGpuError('synthetic CUDA OOM')

    w = {'fatal': Poisoned(), 'normal': p.Worker(), 'shutdown': p.PausedWorker()}[abort]
    store, _, pump = p.setup(w)
    if abort == 'fatal':
        with pytest.raises(p.FatalGpuError):
            await pump.run_once()
    elif abort == 'shutdown':
        task = asyncio.create_task(pump.run_once())
        try:
            await asyncio.wait_for(w.started.wait(), 5)
            assert await pump.refund_held() == 1
        finally:
            w.release.set()
        await task
    if abort != 'normal':
        j = store.rows['jobs', 'first']
        assert j['state'] == 'retry' and j['attempt'] == 0
        j['available_at'] = time.time() - 1
        pump._last_recovery = float('-inf')
        pump.worker = p.Worker()
    assert await pump.run_once() == 1
    j, e = store.rows['jobs', 'first'], store.rows['results', 'first']
    assert j['state'] == 'committed'
    s, b = batch
    b = replace(b, segment_ids=('first',))
    s.client.rows['batch_pipeline_dev_jobs', 'first'] = j
    s.client.rows['batch_pipeline_dev_results', 'first'] = {
        **e,
        'projection': {'state': 'ready', 'speech_seconds': 30, 'persisted_at': NOW - 1},
    }
    assert s.prepare_accounting(b, NOW)['billing_delta'] == (30 if abort == 'normal' else 0)


@pytest.mark.parametrize('refuse', [0, 1, 2])
def test_exhausted_quarantine(setup, monkeypatch, refuse):
    from tests.unit import test_batch_pipeline_quarantine_recovery as q
    from database import llm_usage
    from types import SimpleNamespace
    from utils import stt_cap_dispatch as cap
    from utils.batch_pipeline import quarantine_recovery as qr

    monkeypatch.setattr(qr, 'record_accepted', lambda *a: None)
    client, store, binding, artifacts, stt, recovery = setup
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'true')
    monkeypatch.setenv('STT_CAP_DISPATCH_ENFORCEMENT', 'false')
    monkeypatch.setenv('LADDER_V1_BUDGET_ENFORCEMENT_ENABLED', 'false')
    monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', 'on')
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **kw: 'synthetic-plan')
    yes = SimpleNamespace(managed=True, reason='entitled')
    no = SimpleNamespace(managed=False, reason='plan_allowance_exhausted')
    mock = Mock(side_effect=([yes] * (refuse - 1) + [no] if refuse else []) + [yes] * 5)
    monkeypatch.setattr(cap, 'funded_allowance', mock)
    if refuse:
        assert recovery.recover('bad', binding.owner_id) == 'held'
        assert q.row(client)['allowance_waited'] is True
        assert mock.call_count == refuse and stt.call_count == 0

    recovery.clock = lambda: 3700.0
    assert recovery.recover('bad', binding.owner_id) == 'recovered'
    monkeypatch.setattr(
        'database.batch_pipeline_store.first_pending', lambda *args, **kwargs: q.deepcopy(q.row(client))
    )
    entry = q.OrderedMerge(store).commit_next(binding.owner_id, 3701)
    assert entry['segment_id'] == 'bad'
    ps = q.ProjectionStore(store)
    b = ps.read('bad')[2]
    session = ps.session('bad', b, 3702)

    def assign(tx):
        session.prepare(tx)
        session.speech_seconds = 2
        session.persist(tx)

    ps.run(assign)
    ps.ready('bad', b, 3703)
    a = ps.prepare_accounting(b, 3704)
    assert a['billing_delta'] == (5 if refuse else 3)
    sink = Mock()
    ledger = q.ledger_row(client, b)
    ps._commit_usage(sink, Mock(), ledger, b, a, a['seconds'], 3704)
    assert [(c.args[1].get('totals') or c.args[1])['transcription_seconds'].value for c in sink.set.call_args_list] == [
        5 if refuse else 3
    ] * 2


@pytest.mark.asyncio
async def test_abort_wire():
    from tests.unit import test_batch_pipeline_remote_scheduler as r
    from utils.batch_pipeline.errors import FatalGpuError

    class Gpu:
        def process_batch(self, items, **kw):
            raise FatalGpuError('synthetic')

    def respond(action, body):
        if action == 'pull':
            return 200, {'leases': [r.claim()]}
        if action == 'authorize':
            return 200, {'allowed': [r.IDENTITY['segment_id']], 'retry_after': {}, 'held_reason': {}}
        if action == 'heartbeat':
            return 200, {'lease_until': r.UNTIL}
        return 200, {'disposition': 'deferred', 'changed': True}

    with r.go_server(respond) as (client, calls):
        pump = r.MixedSchedulerPump(
            r.Scheduler(r.MemoryStore()), Gpu(), remote=client, capacity=lambda: r.PoolCapacity(time.time(), 1)
        )
        with pytest.raises(FatalGpuError):
            await pump.run_once(maintain=False)
        assert calls[-1][1]['held_reason'] == 'worker_interrupted'
        assert calls[-1][0] == 'defer'


def test_repeat_billing_contract():
    cases = (
        Path(__file__).resolve().parents[3] / 'backend-go/internal/adapters/sessionstore/testdata/repeat_billing.json'
    )
    for case in json.loads(cases.read_text()):
        job = {'attempt': case['attempts']}
        if case.get('requested'):
            job['release'] = 'manual'
        if case.get('exhausted'):
            job['allowance_waited'] = True
        waived = not case.get('disabled') and service_recovery(job, {})
        assert waived != case['bill'], case['name']


def test_stale_refusal_cannot_change_another_intent(setup):
    from tests.unit.test_batch_pipeline_quarantine_recovery import row

    client, _, binding, _, _, recovery = setup
    job = recovery.protocol.prepare('bad', binding.owner_id, 100)
    assert job['recovery_state'] == 'prepared'
    recovery.protocol.record_exhaustion('bad', 'obsolete')
    assert 'allowance_waited' not in row(client)
    recovery.protocol.record_exhaustion('bad', job['recovery']['token'])
    assert row(client)['allowance_waited'] is True
