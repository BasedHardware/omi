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
    'event',
    [
        'active',
        'toggle',
        'same',
        'prior past_due',
        'prior trialing',
        'past_due',
        'trialing',
        'canceled',
        'legacy',
        'rollback',
        'customer',
        'unconfirmed',
        'prepaid',
        'shopify',
        'discounts',
        'unknown discount',
        'annual',
        'interval count',
        'missing price',
        'no customer',
        'other event',
        'payment not active',
        'event not active',
        'different id',
        'different start',
        'different end',
        'other plan',
    ],
)
async def test_only_a_confirmed_monthly_plus_term_qualifies(page, monkeypatch, event):
    from config import prepaid_year
    from database import users
    from models.users import PlanType
    from routers import payment
    from tests.unit.test_go_paid_release import Account
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
    from utils import stripe_webhook_ledger
    from utils.executors import db_executor, run_blocking

    account = Account(monkeypatch, None)
    account.user.update(stripe_customer_id='cus_owner')
    monkeypatch.setattr(stripe_webhook_ledger, 'webhook_ledger_enabled', lambda: False)
    monkeypatch.setattr(payment, 'get_plan_type_from_price_id', lambda _: PlanType.plus)
    original = page.owner['subscription']
    recurring = dict(interval='month', interval_count=1)
    obj = dict(
        id='sub_paid',
        status='active',
        customer='cus_owner',
        discount=None,
        current_period_start=original['current_period_start'],
        current_period_end=original['current_period_end'],
        items={'data': [{'price': {'id': 'price_synthetic', 'recurring': recurring}}]},
    )
    if event == 'annual':
        recurring['interval'] = 'year'
    if event == 'interval count':
        recurring['interval_count'] = 12
    if event == 'no customer':
        obj['customer'] = 'unknown'
    if event == 'missing price':
        del obj['items']['data'][0]['price']['recurring']
    if event == 'prepaid':
        obj['metadata'] = {'prepaid_code_redemption': '1'}
    if event == 'shopify':
        obj['discount'] = {'coupon': {'id': next(iter(prepaid_year.COUPON_IDS))}, 'end': int(CLOCK + 365 * 86400)}
        assert prepaid_year.year_end(obj)
    if event == 'discounts':
        obj['discounts'] = ['di_unknown']
    if event == 'unknown discount':
        del obj['discount']

    async def save(status='active', previous=None):
        snapshot = {**obj, 'status': status}
        payload = {
            'type': 'customer.subscription.updated',
            'data': {'object': snapshot, 'previous_attributes': previous},
        }
        if event == 'active':
            snapshot['object'] = 'subscription'
            payload = payment.stripe.Event.construct_from(payload, 'fixture')
            snapshot = payload.data.object
        if event == 'other event':
            payload['type'] = 'checkout.session.completed'

        async def handler():
            projected = payment._build_subscription_from_stripe_object(
                snapshot, grant_dunning_grace=True, now=int(CLOCK)
            )
            data = payment._subscription_write_data(projected, snapshot, previous)
            if event == 'payment not active':
                data['_first_week_payment_status'] = 'past_due'
            if event == 'event not active':
                snapshot['status'] = 'past_due'
            if event == 'different id':
                data['stripe_subscription_id'] = 'sub_replacement'
            if event == 'different start':
                data['current_period_start'] += 1
            if event == 'different end':
                data['current_period_end'] -= 1
            if event == 'other plan':
                data['plan'] = 'unlimited_v2'
            await run_blocking(db_executor, users.update_user_subscription.__wrapped__, 'owner', data)
            return {'status': 'success'}

        await stripe_webhook_ledger.dispatch_with_ledger(payload, handler, None)

    await save()
    if event in (
        'active',
        'toggle',
        'same',
        'prior past_due',
        'prior trialing',
        'past_due',
        'trialing',
        'canceled',
        'legacy',
        'rollback',
        'customer',
        'unconfirmed',
    ):
        assert account.user['paid_term_since'] == users.firestore.SERVER_TIMESTAMP
        account.user['paid_term_since'] = page.owner['paid_term_since']
    else:
        assert not account.user.get('paid_term_since')
    if event == 'toggle':
        assert users.set_stripe_renewal_state.__wrapped__('owner', 'sub_paid', cancel_at_period_end=True)
    if event in ('legacy', 'rollback'):
        # A pre-deploy writer replaces the subscription and leaves unknown top-level fields alone.
        account.user['subscription'] = payment._build_subscription_from_stripe_object(obj).model_dump()
    if event in ('same', 'prior past_due', 'prior trialing', 'rollback'):
        await save(previous={'status': event.split()[-1]} if event.startswith('prior') else None)
    if event in ('past_due', 'trialing', 'canceled'):
        await save(event)
        assert not account.user.get('paid_term_since')
        await save()
    if event == 'unconfirmed':
        from models.stripe_subscription_write import subscription_event

        assert subscription_event.get() is None
        users.update_user_subscription.__wrapped__('owner', {**original, '_first_week_payment_status': 'active'})
        assert 'paid_term_customer' not in account.user['subscription']
    if event == 'customer':
        monkeypatch.setattr(
            StrictFirestoreDocument, 'update', lambda ref, data: account.user.update(data), raising=False
        )
        monkeypatch.setattr(payment.stripe.Subscription, 'retrieve', Mock(side_effect=TimeoutError('synthetic')))
        with pytest.raises(TimeoutError):
            payment._update_subscription_from_session('owner', dict(customer='cus_new', subscription='sub_new'))
        assert account.user['stripe_customer_id'] == 'cus_new' and account.user['paid_term_since'] is None
    if account.user.get('paid_term_since') == users.firestore.SERVER_TIMESTAMP:
        account.user['paid_term_since'] = datetime.fromtimestamp(CLOCK - 1, timezone.utc)
    page.owner.update(account.user)
    assert page.store.prepare_accounting(page.binding, CLOCK)['billing_delta'] == (
        0 if event in ('active', 'toggle') else 60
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
