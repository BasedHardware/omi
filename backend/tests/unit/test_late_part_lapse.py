"""A lapse in the owner's minutes ends the proof, also while the coordinator only polls or has retired."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import sync_content_ledger_ref
from tests.unit.test_late_part_allowance import minutes, paid, page, NOW as CLOCK, JOBS, RESULTS, INTAKES
from tests.unit.test_record_partial import audio, pending, source, ROW, NOW
from tests.unit.test_record_retry_next import store, settled, next_wal, first, REQUEST, PROOF, START, RATE
from tests.unit.test_record_raw_gaps import world, READY, SEGMENT, admitted
from utils.batch_pipeline import late_part, record_partial as rp, record_language
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.record_lease_append import wake_partial

HOUR = 3600
LATE = READY + 80 * HOUR
GAP = [{'start': 104.0, 'end': 106.0, 'code': 'frame_overlap'}]


@pytest.fixture
def batch(world, source, minutes, monkeypatch):
    paid(world.rows, 'synthetic', NOW - 1)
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


@pytest.mark.parametrize('hours', [1, 81])
async def test_interrupted_retry_rechecks_proof_only_after_verified_commit(store, settled, minutes, monkeypatch, hours):
    start = first.NOW.timestamp()
    owner = settled[first.USER]
    paid(settled, first.UID, start - 1)
    interrupted = next_wal.prepare(store, **REQUEST)
    assert interrupted

    async def drain(t, artifacts=None, read=None):
        return await rp.drain_partial(store, settled[first.JOB], settled[first.ROW], None, artifacts, read, now=t)

    owner['subscription'] = dict(plan='basic', status='active')
    for h in range(1, hours):
        assert await drain(start + h * HOUR) == {'outcome': 'partial'}
    now = start + hours * HOUR

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(now, timezone.utc)

    monkeypatch.setattr(next_wal, 'datetime', Later)
    successor = next_wal.prepare(store, **REQUEST)
    assert successor and not next_wal.commit(store, interrupted, **PROOF)
    assert next_wal.commit(store, successor, **PROOF)
    paid(settled, first.UID, now)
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
    binding = ProjectionBinding(first.UID, 'job', 'content', ('a',), partial_record=True)
    intake = {'record_partial_wait': {'received_at': start + 10}, 'record_partial_parent': 'recording'}
    assert late_part.verdict(store.client, binding, intake, [{'priority': 0}], {'status': 'processing'}, now + 60) == (
        'unproven' if hours == 81 else None
    )


@pytest.mark.parametrize(
    'event', ['trialing', 'past_due', 'canceled', 'basic', 'shorten', 'change id', 'same', 'toggle']
)
def test_real_subscription_writer_cannot_restore_old_proof(page, monkeypatch, event):
    from database import users
    from tests.unit.test_go_paid_release import Account

    original = dict(page.owner['subscription'])
    account = Account(monkeypatch, original)
    account.user.update(page.owner)

    def write(status='active', **changes):
        users.update_user_subscription.__wrapped__(
            'owner', {**original, **changes, '_first_week_payment_status': status}
        )

    if event == 'basic':
        write(plan='basic')
    elif event == 'shorten':
        write(None, current_period_end=int(NOW))
    elif event == 'change id':
        write(stripe_subscription_id='sub_other')
    elif event == 'toggle':
        write(None, cancel_at_period_end=True)
    elif event != 'same':
        write(event)
    write()
    assert account.user['subscription'] == original
    stamp = account.user['paid_term_since']
    if event not in ('same', 'toggle'):
        assert stamp == users.firestore.SERVER_TIMESTAMP
        stamp = datetime.fromtimestamp(CLOCK - 1, timezone.utc)
    page.owner['paid_term_since'] = stamp
    assert page.store.prepare_accounting(page.binding, CLOCK)['billing_delta'] == (
        0 if event in ('same', 'toggle') else 60
    )


@pytest.mark.parametrize('gap', ['missed', 'listing', '20 errors', '20 hours offline', 'wake race', 'retirement'])
async def test_lapse_during_inventory_gap(batch, source, monkeypatch, gap):
    w = batch
    await stage(w, monkeypatch)
    await w.pass_(READY)
    bill(w, source, READY + 1, 8, 8, NOW)
    assert (await w.pass_(READY + 2))['partial_run']['complete']
    owner = w.rows['users', 'synthetic']
    owner['subscription']['plan'] = 'basic'
    owner['paid_term_since'] = None
    if gap in ('listing', '20 errors'):
        with monkeypatch.context() as patch:
            failure = Mock(side_effect=TimeoutError('synthetic'))
            patch.setattr(rp, 'list_audio_chunks', failure)
            hours = 1 if gap == 'listing' else 20
            for hour in range(1, hours + 1):
                await w.pass_(READY + 2 + hour * HOUR)
            assert failure.call_count == hours
    elif gap == 'wake race':
        original = rp.list_audio_chunks

        def wake(*args, **kwargs):
            wake_partial(w.store, 'synthetic', 'record', READY + HOUR + 3)
            return original(*args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(rp, 'list_audio_chunks', wake)
            await w.pass_(READY + HOUR + 2)
    elif gap == 'retirement':
        for hour in range(1, 25):
            job = await w.pass_(READY + 2 + hour * HOUR)
        assert job['state'] == 'partial_retired'
    else:
        await w.pass_(READY + 2 + (2 if gap == 'missed' else 20) * HOUR)
    owner['subscription']['plan'] = 'plus'
    owner['paid_term_since'] = datetime.fromtimestamp(READY + 25 * HOUR, timezone.utc)
    w.bad = []
    w.add(104, 2 * 16000)
    w.chunks[-1]['raw_created_at'] = NOW
    wake_partial(w.store, 'synthetic', 'record', LATE)
    for _ in range(3):
        await w.pass_(LATE)
    assert admitted(w) == [(100, 110), (104, 106)]
    bill(w, source, LATE + 1, 2, 2, NOW)


@pytest.mark.parametrize(
    'change',
    [
        {'plan': 'unlimited_v2'},
        {'status': 'inactive'},
        {'current_period_start': 1000},
        {'current_period_end': 2000},
        {'stripe_subscription_id': 'sub_changed'},
        {'provider': 'play'},
        {'prepaid': True},
    ],
)
def test_unconfirmed_entitlement_change_ends_proof(page, change):
    from database import users

    incoming = {**page.owner['subscription'], **change}
    assert users._paid_term_patch(page.owner, incoming, None) == {'paid_term_since': None}


@pytest.mark.parametrize(
    'change,status', [({'plan': 'basic'}, 'active'), ({'status': 'inactive'}, 'active'), ({}, 'trialing'), ({}, None)]
)
def test_unconfirmed_or_ineligible_write_cannot_begin_proof(page, change, status):
    from database import users

    incoming = {**page.owner['subscription'], **change}
    assert users._paid_term_patch({}, incoming, status) == {'paid_term_since': None}
