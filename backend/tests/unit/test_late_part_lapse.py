"""A lapse in the owner's minutes ends the proof, also while the coordinator only polls or has retired."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.test_late_part_allowance import minutes, allowance, JOBS, RESULTS, INTAKES
from tests.unit.test_record_partial import audio, pending, source, ROW, NOW
from tests.unit.test_record_retry_next import store, settled, next_wal, first, REQUEST, PROOF, START, RATE
from tests.unit.test_record_raw_gaps import world, READY, SEGMENT, admitted
from utils.batch_pipeline import late_part, live, record_partial as rp, record_language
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
    for h in range(1, 81):
        job = await w.pass_(READY + h * HOUR)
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


def at(hour):
    return READY + 2 + hour * HOUR


async def initial(w, source, monkeypatch):
    await stage(w, monkeypatch)
    await w.pass_(READY)
    bill(w, source, READY + 1, 8, 8, NOW)
    assert (await w.pass_(at(0)))['partial_run']['complete']


def restore(w):
    w.bad = []
    w.add(104, 2 * 16000)
    w.chunks[-1]['raw_created_at'] = NOW


def eligible(w, minutes, paid):
    w.rows['users', 'synthetic']['subscription'] = dict(plan='plus' if paid else 'basic', status='active')
    minutes.answer = allowance() if paid else allowance('plan_allowance_exhausted')


@pytest.mark.parametrize(
    'mode, hours',
    [
        ('continuous', 0),
        ('between polls', 0),
        ('renewal toggle', 1),
        ('observed', 1),
        ('observed', 20),
        ('owner timeout', 1),
        ('owner timeout', 20),
        ('listing error', 1),
        ('listing error', 20),
        ('wake race', 1),
        ('no worker', 1),
        ('no worker', 20),
        ('allowance timeout', 20),
        ('stale replica', 20),
    ],
)
async def test_gap_recovered_after_idle_poll(batch, source, monkeypatch, minutes, mode, hours):
    w = batch
    await initial(w, source, monkeypatch)
    owner = w.rows['users', 'synthetic']
    owner['subscription']['cancel_at_period_end'] = False
    for h in range(1, 21 - hours):
        if mode == 'between polls' and h == 20:
            eligible(w, minutes, False)
            await w.drain(at(h) - 1)
            eligible(w, minutes, True)
        await w.pass_(at(h))
    if mode == 'renewal toggle':
        owner['subscription']['cancel_at_period_end'] = True
    elif hours:
        eligible(w, minutes, False)
    with monkeypatch.context() as patch:
        failure = Mock(side_effect=TimeoutError('synthetic'))
        if mode == 'owner timeout':
            patch.setattr(late_part, 'owner_generation', failure)
            # After the first failure the next poll starts with a full allowance lookup.
            patch.setattr(late_part, 'funded_allowance', failure)
        elif mode == 'listing error':
            patch.setattr(rp, 'list_audio_chunks', failure)
        elif mode == 'allowance timeout':
            patch.setattr(late_part, 'funded_allowance', failure)
        elif mode == 'wake race':
            renew = late_part.renew_mark

            def wake_before_publish(*args):
                result = renew(*args)
                assert result['generation'] is None
                wake_partial(w.store, 'synthetic', 'record', args[-1] + 1)
                return result

            patch.setattr(late_part, 'renew_mark', wake_before_publish)
        for h in range(21 - hours, 21):
            if mode == 'no worker':
                break
            snapshot = pending(source)
            job = await w.pass_(at(h))
            assert job['state'] == 'record_pending' and job['partial_run']['raw_gaps'] == GAP
            assert bool((job['partial_run'].get('minutes') or {}).get('generation')) == (mode == 'renewal toggle')
            if mode == 'stale replica':
                await rp.drain_partial(
                    w.store,
                    snapshot,
                    w.rows[ROW],
                    w.artifacts.client,
                    w.artifacts,
                    live.retained_record_units,
                    now=at(h),
                )
        if mode in ('owner timeout', 'allowance timeout', 'listing error'):
            assert failure.call_count == hours
    eligible(w, minutes, True)
    owner['subscription']['cancel_at_period_end'] = False
    restore(w)
    for h in range(21, 81):
        run = (await w.pass_(at(h)))['partial_run']
    assert run['generation'] == 2 and admitted(w) == [(100, 110), (104, 106)]
    free = mode in ('continuous', 'between polls', 'renewal toggle')
    assert run['minutes']['since'] == (READY if free else at(21))
    bill(w, source, at(80) + 1, 2, 0 if free else 2, NOW)


async def test_a_single_early_lapse_resets_the_clock(batch, source, monkeypatch, minutes):
    await initial(batch, source, monkeypatch)
    for h in range(1, 21):
        eligible(batch, minutes, h != 12)
        await batch.pass_(at(h))
    restore(batch)
    for h in range(21, 81):
        run = (await batch.pass_(at(h)))['partial_run']
    assert run['minutes']['since'] == at(13)
    bill(batch, source, at(80) + 1, 2, 2, NOW)


@pytest.mark.parametrize('mode', ['waiting', 'rescan', 'settled', 'recognized', 'lost claim'])
async def test_open_page_during_a_lapse(batch, source, minutes, monkeypatch, mode):
    w = batch
    await stage(w, monkeypatch)
    await w.pass_(READY)
    if mode not in ('waiting', 'lost claim'):
        wake_partial(w.store, 'synthetic', 'record', at(0))
    eligible(w, minutes, False)
    if mode == 'lost claim':
        renew = late_part.renew_mark

        def race(*args):
            result = renew(*args)
            wake_partial(w.store, 'synthetic', 'record', at(1) + 1)
            return result

        with monkeypatch.context() as patch:
            patch.setattr(late_part, 'renew_mark', race)
            await w.pass_(at(1))
        assert pending(source)['partial_run']['minutes'] == {'checked_at': at(1)}
        return
    for h in range(1, 21):
        run = (await w.pass_(at(h)))['partial_run']
        assert run['minutes'] == {'checked_at': at(h), 'generation': None}
    eligible(w, minutes, True)
    replan = mode in ('settled', 'recognized')
    if replan:
        if mode == 'recognized':
            bill(w, source, at(20) + 1, 8, 8, NOW)
        else:
            w.rows[JOBS, rp.digest([rp.page_content(run), 0])]['state'] = 'committed'
        run = (await w.pass_(at(21)))['partial_run']
        assert run['complete'] and run['fingerprint'] == '' and 'rescan_pending' not in run
        restore(w)
    for h in range(21, 81):
        run = (await w.pass_(at(h)))['partial_run']
    assert run['minutes']['since'] == at(21)
    speech = 2 if replan else 8
    bill(w, source, at(80) + 1, speech, speech, NOW)


@pytest.mark.parametrize(
    'first, elapsed, charge',
    [
        ('ok', 61, 2),
        ('ok', 72 * HOUR, 2),
        ('ok', 72 * HOUR + 1, 0),
        ('timeout', 73 * HOUR, 2),
        ('timeout', 80 * HOUR, 0),
        ('unavailable', 80 * HOUR, 0),
        ('exhausted', 80 * HOUR, 2),
    ],
)
async def test_gap_recovered_after_retirement(batch, source, monkeypatch, minutes, first, elapsed, charge):
    w = batch
    await initial(w, source, monkeypatch)
    spy = Mock(wraps=late_part.owner_generation)
    monkeypatch.setattr(late_part, 'owner_generation', spy)
    reads = minutes.reads
    for h in range(1, 25):
        snapshot = pending(source)
        job = await w.pass_(at(h))
        await rp.drain_partial(
            w.store, snapshot, w.rows[ROW], w.artifacts.client, w.artifacts, live.retained_record_units, now=at(h)
        )
    assert job['state'] == 'partial_retired' and 'minutes' not in job['partial_run']
    assert spy.call_count == 24 and minutes.reads == reads
    eligible(w, minutes, False)
    assert (await w.drain(READY + 65 * HOUR))['outcome'] == 'partial'
    assert pending(source)['state'] == 'partial_retired'
    eligible(w, minutes, first != 'exhausted')
    restore(w)
    wake_partial(w.store, 'synthetic', 'record', LATE)
    with monkeypatch.context() as patch:
        if first == 'timeout':
            patch.setattr(late_part, 'owner_generation', Mock(side_effect=TimeoutError('synthetic')))
        if first == 'unavailable':
            minutes.answer = allowance('allowance_unavailable')
        await w.pass_(LATE)
    await w.pass_(LATE + 60)
    eligible(w, minutes, True)
    for h in range(1, elapsed // HOUR + 1):
        await w.pass_(LATE + h * HOUR)
    run = pending(source)['partial_run']
    assert run['generation'] == 2 and admitted(w) == [(100, 110), (104, 106)]
    assert run['minutes']['since'] == (LATE if first == 'ok' else LATE + HOUR)
    bill(w, source, LATE + elapsed, 2, charge, NOW)


@pytest.mark.parametrize('hours', [1, 81])
async def test_interrupted_retry_rechecks_proof_only_after_verified_commit(store, settled, minutes, monkeypatch, hours):
    start = first.NOW.timestamp()
    owner = settled[first.USER]
    owner['subscription'] = dict(plan='plus', status='active')
    mark = late_part.renew_mark(store.client, first.UID, None, start)
    settled[first.JOB]['partial_run']['minutes'] = mark
    interrupted = next_wal.prepare(store, **REQUEST)
    assert interrupted

    async def drain(t, artifacts=None, read=None):
        return await rp.drain_partial(store, settled[first.JOB], settled[first.ROW], None, artifacts, read, now=t)

    owner['subscription'] = dict(plan='basic', status='active')
    minutes.answer = allowance('plan_allowance_exhausted')
    for h in range(1, hours):
        assert await drain(start + h * HOUR) == {'outcome': 'partial'}
    assert settled[first.JOB]['partial_run']['minutes'] == mark
    owner['subscription'] = dict(plan='plus', status='active')
    minutes.answer = allowance()
    now = start + hours * HOUR

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(now, timezone.utc)

    monkeypatch.setattr(next_wal, 'datetime', Later)
    successor = next_wal.prepare(store, **REQUEST)
    assert successor and not next_wal.commit(store, interrupted, **PROOF)
    assert next_wal.commit(store, successor, **PROOF)
    assert settled[first.JOB]['partial_run'].get('minutes') == (mark if hours == 1 else None)
    plans = []

    def stage_plan(seed, plan, **kwargs):
        plans.append(plan)
        return 'test-plan'

    artifacts = SimpleNamespace(
        authorize=lambda seed: None, key_for_owner=lambda uid: None, stage_record_plan=stage_plan
    )

    def read(*args, **kwargs):
        yield START + 1, 9, [dict(path='synthetic', generation=1, start_frame=0, offset_frame=0, frames=RATE * 9)]

    chunk = dict(path='synthetic', generation=1, created_at=start + 10)
    monkeypatch.setattr(rp, 'list_audio_chunks', lambda *a, **kw: [chunk])
    await drain(now, artifacts, read)
    run = settled[first.JOB]['partial_run']
    assert run['generation'] == 2 and plans[0]['page_received_at'] == [start + 10]
    if hours == 81:
        assert run['minutes']['since'] == now
        for arrival, expected in [(start + 10, 'unproven'), (now, None)]:
            intake = {'record_partial_wait': late_part.page_wait(run['minutes'], arrival)}
            assert (
                late_part.verdict(store.client, first.UID, intake, [{}], lambda: settled[first.JOB], now + 60)
                == expected
            )


async def test_failed_listing_on_immediate_wake_invalidates_proof(batch, source, monkeypatch):
    await initial(batch, source, monkeypatch)
    wake_partial(batch.store, 'synthetic', 'record', at(0) + 1)
    monkeypatch.setattr(rp, 'list_audio_chunks', Mock(side_effect=TimeoutError('synthetic')))
    job = await batch.pass_(at(0) + 2)
    assert job['partial_run']['minutes'] == {'checked_at': at(0) + 2}
