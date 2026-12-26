"""A lapse in the owner's minutes ends the proof, also while the coordinator only polls or has retired."""

from unittest.mock import AsyncMock, Mock

import pytest

from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.test_late_part_allowance import minutes, allowance, JOBS, RESULTS, INTAKES
from tests.unit.test_record_partial import audio, pending, source, ROW, NOW
from tests.unit.test_record_raw_gaps import world, READY, SEGMENT, admitted
from utils.batch_pipeline import record_partial as rp, record_language
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.record_lease_append import wake_partial

HOUR = 3600
LATE = READY + 80 * HOUR
GAP = [{'start': 104.0, 'end': 106.0, 'code': 'frame_overlap'}]


@pytest.fixture
def batch(world, source, minutes, monkeypatch):
    world.rows['users', 'synthetic']['subscription'] = {'plan': 'plus', 'status': 'active'}
    world.rows[ROW].update(
        external_data={'server_batch_only': True},
        has_content=True,
        server_batch_audio_start=100,
        server_batch_audio_end=110,
    )
    job = pending(source)
    job['record_snapshot']['server_batch_only'] = True
    world.store.run(lambda tx: tx.put('jobs', SEGMENT, job))
    proof = dict(stt_language='en', stt_language_evidence='audio_lid', stt_language_confidence=0.99)
    monkeypatch.setattr(record_language, 'classify_wav', AsyncMock(return_value=proof))
    monkeypatch.setattr(record_language, 'ServingLanguageProbeGuard', lambda *a, **kw: Mock())
    for chunk in world.chunks:
        chunk['created_at'] = NOW
    return world


async def stage(w, monkeypatch, legacy=False):
    await w.pass_(NOW)
    job = await w.pass_(READY)
    assert job['partial_coordinator']
    with monkeypatch.context() as patch:
        if legacy:
            original = w.artifacts.stage_record_plan

            def before(seed, plan, **kwargs):
                plan.pop('page_received_at')
                return original(seed, plan, **kwargs)

            patch.setattr(w.artifacts, 'stage_record_plan', before)
        run = (await w.pass_(READY))['partial_run']
    assert run['raw_gaps'] == GAP and run['raw_gap_count'] == 1
    return run


def bill(w, source, now, speech, expected, arrival):
    run = pending(source)['partial_run']
    key = rp.page_content(run)
    job = w.rows[JOBS, rp.digest([key, 0])]
    raw = job['projection_binding']
    binding = ProjectionBinding(**{**raw, 'segment_ids': tuple(raw['segment_ids'])})
    assert len(binding.segment_ids) == 1
    intake = w.rows[INTAKES, binding.job_id]
    assert intake['server_batch_only'] and intake['record_partial_wait']['received_at'] == arrival
    w.rows[RESULTS, binding.segment_ids[0]] = {'projection': {'state': 'ready', 'speech_seconds': speech}}
    store = ProjectionStore(w.store)
    ref = sync_content_ledger_ref(store.client, 'synthetic', key)
    ledger = w.rows[ref.path]
    accounting = store.prepare_accounting(binding, now)
    billed = accounting['billing_delta']
    assert accounting['late_part_seconds'] == speech - billed
    for replay in (False, True):
        tx = Mock()
        store._commit_usage(tx, ref, ledger, binding, accounting, speech, now)
        writes = [call.args[1] for call in tx.set.call_args_list if 'hourly_usage' in call.args[0].path]
        assert sum(row['transcription_seconds'].value for row in writes) == (0 if replay else billed)
        if not replay:
            ledger.update(tx.update.call_args.args[1], status='completed')
        else:
            assert not tx.update.called
    assert (ledger['usage_committed_seconds'], ledger['allowance_billed_seconds']) == (speech, billed)
    assert billed == expected


@pytest.mark.parametrize('legacy', [False, True])
@pytest.mark.parametrize('restored,charge', [(NOW, 0), (LATE, 2)])
async def test_gap_and_late_page(batch, source, monkeypatch, legacy, restored, charge):
    w = batch
    await stage(w, monkeypatch, legacy)
    job = await w.pass_(LATE)
    assert job['partial_run']['raw_gaps'] == GAP
    assert admitted(w) == [(100, 110)]
    bill(w, source, LATE + 1, 8, 0, NOW)
    w.bad = []
    w.add(104, 2 * 16000)
    w.chunks[-1]['raw_created_at'] = restored
    for _ in range(2):
        wake_partial(w.store, 'synthetic', 'record', LATE + 2)
    for _ in range(3):
        run = (await w.pass_(LATE + 2))['partial_run']
    assert run['generation'] == 2 and not run['raw_gaps']
    assert run['coverage'] == [{'start': 100 * 16000, 'end': 104 * 16000}, {'start': 106 * 16000, 'end': 110 * 16000}]
    bill(w, source, LATE + 3, 2, charge, restored)
    for dt in (4, HOUR + 5, 2 * HOUR + 6):
        run = (await w.pass_(LATE + dt))['partial_run']
    assert run['complete'] and run['coverage'] == [{'start': 100 * 16000, 'end': 110 * 16000}]
    assert admitted(w) == [(100, 110), (104, 106)]
    assert w.rows[ROW]['record_audio_partial'] and not w.rows[ROW]['record_audio_closed']


@pytest.mark.parametrize('lapse', [False, True])
async def test_gap_recovered_after_idle_poll(batch, source, monkeypatch, minutes, lapse):
    """While an old pack is unreadable the coordinator polls once an hour. A lapse must reset the mark."""
    w = batch
    await stage(w, monkeypatch)
    await w.pass_(READY)
    bill(w, source, READY + 1, 8, 8, NOW)
    assert (await w.pass_(READY + 2))['partial_run']['complete']
    owner = w.rows['users', 'synthetic']
    paid = dict(owner['subscription'])
    if lapse:
        owner['subscription'] = {'plan': 'basic', 'status': 'active'}
        minutes.answer = allowance('plan_allowance_exhausted')
    for h in range(1, 21):
        job = await w.pass_(READY + 2 + h * HOUR)
        assert job['state'] == 'record_pending' and job['partial_run']['raw_gaps'] == GAP
    owner['subscription'] = paid
    minutes.answer = allowance()
    w.bad = []
    w.add(104, 2 * 16000)
    w.chunks[-1]['raw_created_at'] = NOW
    for h in range(21, 81):
        run = (await w.pass_(READY + 2 + h * HOUR))['partial_run']
    assert run['generation'] == 2 and admitted(w) == [(100, 110), (104, 106)]
    bill(w, source, LATE + 3, 2, 2 if lapse else 0, NOW)


async def test_gap_recovered_after_retirement(batch, source, monkeypatch, minutes):
    w = batch
    await stage(w, monkeypatch)
    await w.pass_(READY)
    bill(w, source, READY + 1, 8, 8, NOW)
    assert (await w.pass_(READY + 2))['partial_run']['complete']
    for h in range(1, 25):
        job = await w.pass_(READY + 2 + h * HOUR)
    assert job['state'] == 'partial_retired'
    owner = w.rows['users', 'synthetic']
    paid = dict(owner['subscription'])
    owner['subscription'] = {'plan': 'basic', 'status': 'active'}
    minutes.answer = allowance('plan_allowance_exhausted')
    assert (await w.drain(READY + 65 * HOUR))['outcome'] == 'partial'
    assert pending(source)['state'] == 'partial_retired'
    owner['subscription'] = paid
    minutes.answer = allowance()
    w.bad = []
    w.add(104, 2 * 16000)
    w.chunks[-1]['raw_created_at'] = NOW
    wake_partial(w.store, 'synthetic', 'record', LATE)
    for dt in [0, 60]:
        run = (await w.pass_(LATE + dt))['partial_run']
    assert run['generation'] == 2 and admitted(w) == [(100, 110), (104, 106)]
    bill(w, source, LATE + 61, 2, 2, NOW)
