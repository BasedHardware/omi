"""Settlement after a retry uses server history even after the temporary state is gone."""

import asyncio
from dataclasses import asdict, replace

import pytest

from database.batch_pipeline_projection_usage import service_recovery
from tests.unit.test_batch_service_recovery import NOW, UID, batch, piece
from tests.unit.test_batch_provider_stt import world


@pytest.mark.parametrize('case', ['expiry', 'failure', 'handback', 'normal'])
def test_retried_speech_through_ordered_merge(batch, case):
    from tests.unit.test_batch_pipeline_scheduler import (
        MemoryStore,
        Scheduler,
        OrderedMerge,
        item,
        WorkResult,
        Priority,
    )

    store = MemoryStore()
    scheduler = Scheduler(store)
    scheduler.enqueue(item('seg', owner=UID, capture=NOW, duration=40, priority=Priority.FRESH), NOW)
    lease = scheduler.pull(NOW)[0]
    if case == 'expiry':
        assert scheduler.recover(NOW + 181) == 1
    elif case == 'failure':
        assert scheduler.fail('seg', lease.token, NOW + 1)
    elif case == 'handback':
        assert scheduler.release('seg', lease.token, NOW + 1)
    at = NOW + 1
    if case != 'normal':
        assert scheduler.recover(NOW + 186) == 1
        lease = scheduler.pull(NOW + 186)[0]
        at = NOW + 187
    assert scheduler.complete(WorkResult('seg', 'gs://test/seg'), lease.token, at)
    entry = OrderedMerge(store).commit_next(UID, at + 1)
    target, binding = batch
    target.client.rows['batch_pipeline_dev_jobs', 'seg'] = store.rows['jobs', 'seg']
    target.client.rows['batch_pipeline_dev_results', 'seg'] = {
        **entry,
        'projection': {'state': 'ready', 'speech_seconds': 30, 'persisted_at': at + 2},
    }
    accounting = target.prepare_accounting(binding, at + 3)
    assert accounting['billing_delta'] == (30 if case == 'normal' else 0)
    assert accounting['updates']['speech_seconds'].value == 30
    assert bool(entry.get('service_recovery')) == (case != 'normal')


@pytest.mark.parametrize('seconds', [30, 3600])
def test_waiver_preserves_gross_price_and_quantity(batch, monkeypatch, seconds):
    store, binding = batch
    piece(store, 'seg', seconds, service_recovery=True)

    def cost(mode):
        monkeypatch.setenv('BATCH_SERVICE_RECOVERY_WAIVER', mode)
        data = store.prepare_accounting(binding, NOW)
        assert data['billing_delta'] == (0 if mode == 'on' else seconds)
        (shadow,) = [value for k, value in data['updates'].items() if k.startswith('shadow_')]
        leaf = shadow['features']['transcription']['funding']['omi']
        return tuple(leaf[k].value for k in ('micro_units', 'quantity_attributed_seconds', 'legacy_counter_seconds'))

    normal = cost('off')
    assert normal[0] > 0 and normal[1:] == (seconds, seconds)
    assert cost('on') == normal


@pytest.mark.parametrize('legacy', [False, True])
def test_reauthorization_preserves_exhausted_allowance_after_repair(batch, monkeypatch, legacy):
    from tests.unit.test_batch_allowance_legacy_period import setup_admission, DEC_ENQUEUE, admission, Scheduler

    monkeypatch.setenv('BATCH_ALLOWANCE_PARK_ENABLED', 'off')
    store, receipt, funded, _, _ = setup_admission(monkeypatch, DEC_ENQUEUE)
    assert receipt()['held_reason'] == {'segment': 'allowance_exhausted'}
    scheduler = Scheduler(store)
    assert scheduler.defer(
        'segment',
        store.rows['jobs', 'segment']['token'],
        DEC_ENQUEUE + 2,
        held_reason='allowance_exhausted',
        admission_refused=True,
    )
    if legacy:
        # A denial committed by an older worker has only the temporary reason.
        store.rows['jobs', 'segment'].pop('allowance_waited', None)
    assert scheduler.recover(DEC_ENQUEUE + 3700) == 1
    lease = scheduler.pull(DEC_ENQUEUE + 3701)[0]
    funded.return_value = (True, 'entitled')
    result = asyncio.run(
        admission.authorize(store, [{'segment_id': 'segment', 'token': lease.token}], now=DEC_ENQUEUE + 3702)
    )
    assert result['allowed'] == ['segment']
    job = store.rows['jobs', 'segment']
    target, binding = batch
    piece(target, 'seg', 30)
    target.client.rows['batch_pipeline_dev_jobs', 'seg'] = job
    target.client.rows['batch_pipeline_dev_results', 'seg']['projection_redriven_at'] = NOW - 5
    assert target.prepare_accounting(binding, NOW)['billing_delta'] == 30


@pytest.mark.parametrize('deny_at', [1, 2])
def test_provider_funding_recheck_keeps_exhaustion_after_repair(batch, world, monkeypatch, deny_at):
    from tests.unit import test_batch_provider_stt as setup
    from tests.unit.test_batch_pipeline_projection_release import rows, store_for, ProjectionReleaseStore

    monkeypatch.setenv('BATCH_ALLOWANCE_HOLD_RETRY_SECONDS', '1800')
    _, store = world
    binding = setup.admit(monkeypatch, store, [setup.item('held', 10)], 'content-p', setup.JA)
    artifacts, vendor = setup.Artifacts(), setup.Vendor()
    decisions = iter([True] * (deny_at - 1) + [(False, 'allowance_exhausted')])
    denied = setup.stage(store, artifacts, vendor, allowed=lambda *_: next(decisions)).run('held')
    assert denied.outcome == 'deferred' and vendor.calls == 0
    assert setup.stage(store, artifacts, vendor, now=2050.0).run('held').reason == 'processed'
    entry = setup.OrderedMerge(store).commit_next(setup.OWNER, 2051.0)
    job = setup.job(store, 'held')
    actual = next(iter(artifacts.results.values()))['speech_seconds']
    seeded = rows()
    jk = ('batch_pipeline_prod_jobs', 'held')
    rk = ('batch_pipeline_prod_results', 'held')
    seeded[jk] = {**job, 'projection_binding': asdict(binding), 'recovery_state': 'held'}
    seeded[rk] = {**entry, **seeded[rk]}
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    client, st = store_for(seeded)
    assert ProjectionReleaseStore(st).release('held', 2052.0, placeable=lambda *a: True)
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    target, b = batch
    target.client.rows['batch_pipeline_dev_jobs', 'held'] = client.rows[jk]
    target.client.rows['batch_pipeline_dev_results', 'held'] = {
        **client.rows[rk],
        'projection_state': 'ready',
        'projection': {'state': 'ready', 'speech_seconds': actual, 'persisted_at': 2053.0},
    }
    assert target.prepare_accounting(replace(b, segment_ids=('held',)), NOW)['billing_delta'] == int(actual) == 2
    assert not service_recovery(client.rows[jk], client.rows[rk])
